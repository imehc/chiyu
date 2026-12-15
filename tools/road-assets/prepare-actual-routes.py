#!/usr/bin/env python3
"""将真实道路中心线和共用 DEM 高程转换为 Blender 路线输入；高程为估算值。"""
import argparse
import json
import math
from pathlib import Path
import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString, Point
from road_geometry import round_path_corners, smooth_vertical_profile

SOURCE = Path("public/road/wulong/roads.geojson")
GRID = Path("/private/tmp/cesium-road-source/terrain.npz")
OUTPUT = Path("/private/tmp/cesium-road-source/actual-routes.json")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roads",type=Path,default=SOURCE)
    parser.add_argument("--grid",type=Path,default=GRID)
    parser.add_argument("--output",type=Path,default=OUTPUT)
    args=parser.parse_args()
    data = np.load(args.grid)
    dx, dy, dz = data["x"], data["y"], data["z"]
    def height(xy):
        x,y=xy.T
        ix=np.clip(np.searchsorted(dx,x)-1,0,len(dx)-2)
        iy=np.clip(np.searchsorted(dy,y)-1,0,len(dy)-2)
        tx=(x-dx[ix])/(dx[ix+1]-dx[ix]); ty=(y-dy[iy])/(dy[iy+1]-dy[iy])
        return ((1-tx)*(1-ty)*dz[iy,ix]+tx*(1-ty)*dz[iy,ix+1]+(1-tx)*ty*dz[iy+1,ix]+tx*ty*dz[iy+1,ix+1])
    origin=data["origin"]
    lon,lat=np.radians(origin[:2])
    frame=np.array([[-math.sin(lon),math.cos(lon),0],[-math.sin(lat)*math.cos(lon),-math.sin(lat)*math.sin(lon),math.cos(lat)],[math.cos(lat)*math.cos(lon),math.cos(lat)*math.sin(lon),math.sin(lat)]])
    ecef=Transformer.from_crs(4979,4978,always_xy=True)
    center=np.array(ecef.transform(*origin))
    road_data=json.loads(args.roads.read_text())
    features={f["id"]:f for f in road_data["features"]}
    result={"source":"OpenFreeMap / OpenMapTiles / OpenStreetMap, EPSG:4326", "heightSource":"Shared Copernicus DEM; approximate, not surveyed", "routes":[], "contextRoads":[]}
    for role,ids,name,width,speed in (("highway",[398],"实际干道 · 武隆山区路段",9.0,45),("mountain",[205,7],"实际山路 · 盘山及隧道路段",7.2,30)):
        paths=[]
        for fid in ids:
            geographic=np.array(features[fid]["geometry"]["coordinates"])
            zero=np.column_stack(ecef.transform(geographic[:,0],geographic[:,1],np.zeros(len(geographic))))
            xy=((zero-center)@frame.T)[:,:2]
            levels=height(xy)
            world=np.column_stack(ecef.transform(geographic[:,0],geographic[:,1],levels))
            xy=((world-center)@frame.T)[:,:2]
            paths.append((xy,features[fid]["properties"].get("brunnel","surface")))
        points,kinds=paths[0][0], [paths[0][1]]*len(paths[0][0])
        for path,kind in paths[1:]:
            choices=[(np.linalg.norm(a[-1]-b[0]),a,b,flip_a) for flip_a,a in ((False,points),(True,points[::-1])) for b in (path,path[::-1])]
            distance,a,b,flip=min(choices,key=lambda v:v[0])
            if distance>2: raise RuntimeError(f"Source road sections do not connect: {distance}")
            if flip:kinds=kinds[::-1]
            points=np.vstack((a,b[1:]))
            kinds[-1]=kind
            kinds=kinds+[kind]*(len(b)-1)
        station=np.r_[0,np.cumsum(np.linalg.norm(np.diff(points,axis=0),axis=1))]
        source_line=LineString(points)
        boundaries=[0,*np.flatnonzero(np.array(kinds[1:])!=np.array(kinds[:-1]))+1,len(points)-1]
        sections=[]
        for a,b in zip(boundaries[:-1],boundaries[1:]):
            if b<=a:continue
            clean=np.array(LineString(points[a:b+1]).simplify(.3).coords)
            curve=round_path_corners(clean,max_deviation=1.0,spacing=4)
            sections.append(curve if not sections else curve[1:])
        xy=np.vstack(sections)
        deviations=np.array([source_line.distance(Point(p)) for p in xy])
        if deviations.max()>1.35:raise RuntimeError(f"Rounded road leaves its source corridor: {deviations.max()}")
        source_station=np.array([source_line.project(Point(p)) for p in xy])
        nearest=np.clip(np.searchsorted(station,source_station,side="right")-1,0,len(kinds)-1)
        resampled_kinds=[kinds[i] if kinds[i] in ("tunnel","bridge") else "surface" for i in nearest]
        ground=height(xy)
        # 自适应弯道采样不能改变实际平滑距离。
        distances=np.r_[0,np.cumsum(np.linalg.norm(np.diff(xy,axis=0),axis=1))]
        regular=np.arange(0,distances[-1]+4,4)
        heights=np.interp(regular,distances,ground)
        filtered=np.convolve(np.pad(heights,4,mode="edge"),np.ones(9)/9,mode="valid")
        z=np.interp(distances,regular,filtered)+0.2
        tunnels=np.flatnonzero(np.array(resampled_kinds)=="tunnel")
        portal=None
        if len(tunnels):
            a,b=int(tunnels[0]),int(tunnels[-1]); portal=[a,b]
            z[a:b+1]=np.interp(distances[a:b+1],distances[[a,b]],[ground[a]-1,ground[b]-1])
        z=smooth_vertical_profile(xy,z,max_grade=0.24,vertical_radius=180,fixed_interval=tuple(portal) if portal else None)
        axis=np.column_stack((xy,z))
        tangents=np.gradient(xy,axis=0); tangents/=np.linalg.norm(tangents,axis=1)[:,None]
        normal=np.column_stack((-tangents[:,1],tangents[:,0]))
        driving=axis.copy(); driving[:,:2]-=normal*1.5; driving[:,2]+=.18-.02*1.5
        result["routes"].append({"id":role,"sourceFeatureIds":ids,"name":name,"axis":axis.tolist(),"points":driving.tolist(),"kind":resampled_kinds,"width":width,"speedKph":speed,"dualBore":False,"portalIndices":portal,"ground":ground.tolist()})
    # 保留漫游路线之外的真实 OSM 支路，避免车辆视角只剩两条孤立道路。
    # 支路不做漫游和隧道布尔切割，按同一 DEM 密集采样贴合地表。
    primary_ids={fid for route in result["routes"] for fid in route["sourceFeatureIds"]}
    widths={"trunk":8.0,"primary":7.5,"secondary":6.5,"tertiary":5.5,"minor":4.2,"service":3.2}
    for feature in road_data["features"]:
        fid=feature["id"]
        road_class=feature["properties"].get("class","minor")
        if fid in primary_ids or road_class not in widths or feature["properties"].get("brunnel","surface")!="surface":
            continue
        geographic=np.asarray(feature["geometry"]["coordinates"],dtype=float)
        if len(geographic)<2:
            continue
        zero=np.column_stack(ecef.transform(geographic[:,0],geographic[:,1],np.zeros(len(geographic))))
        xy=((zero-center)@frame.T)[:,:2]
        levels=height(xy)
        world=np.column_stack(ecef.transform(geographic[:,0],geographic[:,1],levels))
        xy=((world-center)@frame.T)[:,:2]
        if not np.any((np.abs(xy[:,0])<3100)&(np.abs(xy[:,1])<3100)):
            continue
        clean=np.asarray(LineString(xy).simplify(.8).coords)
        if len(clean)<2:
            continue
        curve=round_path_corners(clean,max_deviation=.65,spacing=6)
        distance=np.r_[0,np.cumsum(np.linalg.norm(np.diff(curve,axis=0),axis=1))]
        if distance[-1]<30:
            continue
        ground=height(curve)
        axis=np.column_stack((curve,ground+.14))
        result["contextRoads"].append({"id":f"context-{fid}","sourceFeatureIds":[fid],"roadClass":road_class,
            "axis":axis.tolist(),"kind":["surface"]*len(axis),"width":widths[road_class],"dualBore":False})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":")))
    print(json.dumps({"output":str(args.output),"routes":[{"id":r["id"],"points":len(r["axis"]),"sourceFeatureIds":r["sourceFeatureIds"],"portalIndices":r["portalIndices"],"maxEarthwork":float(np.max(np.abs(np.array(r["axis"])[:,2]-r["ground"])))} for r in result["routes"]],"contextRoads":len(result["contextRoads"])},ensure_ascii=False),flush=True)


if __name__=="__main__":main()
