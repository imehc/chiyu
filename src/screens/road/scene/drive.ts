import {
	type BufferGeometry,
	DirectionalLight,
	FogExp2,
	HemisphereLight,
	InstancedMesh,
	type Material,
	Mesh,
	MeshBasicMaterial,
	MeshStandardMaterial,
	PCFShadowMap,
	PerspectiveCamera,
	Scene,
	Texture,
	WebGLRenderer,
} from "three";
import wasm from "three/addons/libs/draco/gltf/draco_decoder.wasm?url";
import js from "three/addons/libs/draco/gltf/draco_wasm_wrapper.js?url";
import { DRACOLoader } from "three/addons/loaders/DRACOLoader.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { drivePose, type RoadRoute } from "../roam/route";
import type { RoadQuality } from "../types";
import {
	detailMaterial,
	grainTexture,
	skyDome,
	tunnelDetails,
	woodlands,
} from "./landscape";

/** A fixed ENU corridor. Decode each tile once, share materials across GLBs,
 * and avoid fetching, evicting or replacing geometry during a bend. */
export async function prepareDrive(
	container: HTMLDivElement,
	manifest: URL,
	terrainUrl: string,
	routes: RoadRoute[],
	signal: AbortSignal,
) {
	const scene = new Scene();
	const camera = new PerspectiveCamera(48, 1, 0.55, 6500);
	const renderer = new WebGLRenderer({
		antialias: true,
		powerPreference: "high-performance",
	});
	const canvas = renderer.domElement;
	canvas.className = "road-drive";
	canvas.setAttribute("aria-hidden", "true");
	const decoder = new DRACOLoader()
		.setDecoderPath({ js, wasm })
		.setWorkerLimit(3);
	const loader = new GLTFLoader().setDRACOLoader(decoder);
	const materials = new Map<string, Promise<Material>>();
	const grain = grainTexture();
	const textures = new Set<Texture>([grain]);
	const sky = skyDome(grain);
	scene.add(sky);
	const tunnel = routes.flatMap((route) =>
		route.points.filter((p) => p.kind === "tunnel"),
	);
	const portal = tunnelDetails(tunnel, grain);
	if (portal) scene.add(portal.group);
	const sun = new DirectionalLight(0xfff1db, 2.85);
	scene.add(new HemisphereLight(0xe0efff, 0xb5ae8c, 1.53), sun, sun.target);
	scene.fog = new FogExp2(0xc3d4dd, 0.00083);
	renderer.shadowMap.enabled = true;
	renderer.shadowMap.type = PCFShadowMap;
	sun.castShadow = true;
	sun.shadow.mapSize.set(2048, 2048);
	Object.assign(sun.shadow.camera, {
		left: -52,
		right: 52,
		bottom: -52,
		top: 52,
		near: 5,
		far: 240,
	});
	sun.shadow.camera.updateProjectionMatrix();
	sun.shadow.normalBias = 0.035;
	sun.shadow.bias = -0.00012;
	sun.shadow.autoUpdate = false;
	loader.register((parser) => ({
		name: "road-shared-materials",
		loadMaterial(index) {
			const name: string = parser.json.materials[index].name;
			const existing = materials.get(name);
			if (existing) return existing;
			const pending = parser.loadMaterial(index).then((material) => {
				for (const t of Object.values(material))
					if (t instanceof Texture) textures.add(t);
				if (material instanceof MeshStandardMaterial) {
					if (material.map) material.map.anisotropy = 8;
					if (name === "asphalt") material.normalScale.multiplyScalar(0.32);
					if (name === "steel") {
						material.metalness = 0.32;
						material.roughness = 0.65;
						material.color.setHex(0xdbe9ff);
					}
					if (name === "rock") material.color.setHex(0xafa68d);
				}
				if (material instanceof MeshBasicMaterial && material.map)
					material.map.anisotropy = 8;
				return material;
			});
			materials.set(name, pending);
			return pending;
		},
	}));
	async function load(uri: string) {
		const url = new URL(uri, manifest);
		const response = await fetch(url, { signal });
		if (!response.ok) throw new Error(`无法加载驾驶路段 ${url.pathname}`);
		const gltf = await loader.parseAsync(
			await response.arrayBuffer(),
			new URL(".", url).href,
		);
		const group = gltf.scene;
		group.traverse((mesh) => {
			if (!(mesh instanceof Mesh)) return;
			const name = mesh.material.name;
			// GLTFLoader clones materials for derivative tangents, losing shader hooks.
			if (name === "asphalt") {
				// Convert the authored U channel to metres for either export scale.
				const { uv } = mesh.geometry.attributes;
				let extent = 0;
				for (let i = 0; i < uv.count; i++)
					extent = Math.max(extent, Math.abs(uv.getX(i)));
				const scale = extent < 1 ? 8 : 2;
				for (let i = 0; i < uv.count; i++) uv.setX(i, uv.getX(i) * scale);
			}
			if (["terrain", "asphalt", "tunnel", "tunnel-asphalt"].includes(name))
				detailMaterial(mesh.material, grain, portal?.lighting);
			mesh.visible = name !== "asphalt-crack";
			mesh.castShadow = [
				"steel",
				"concrete",
				"rock",
				"pole",
				"sign-yellow",
			].includes(name);
			mesh.receiveShadow = [
				"asphalt",
				"terrain",
				"rock",
				"shoulder",
				"concrete",
				"white",
				"yellow",
			].includes(name);
		});
		scene.add(group);
		return group;
	}
	function resize(quality: RoadQuality) {
		const w = Math.max(1, container.clientWidth),
			h = Math.max(1, container.clientHeight);
		const pixels =
			quality === "high" ? 3686400 : quality === "standard" ? 2073600 : 1036800;
		const scale = Math.min(
			window.devicePixelRatio,
			Math.sqrt(pixels / (w * h)),
		);
		const width = Math.round(w * scale),
			height = Math.round(h * scale);
		if (canvas.width !== width || canvas.height !== height)
			renderer.setSize(width, height, false);
		camera.aspect = w / h;
		camera.fov = Math.max(
			36,
			Math.min(
				65,
				(Math.atan(Math.tan(Math.PI / 5) / camera.aspect) * 360) / Math.PI,
			),
		);
		camera.updateProjectionMatrix();
		sun.castShadow = quality !== "low";
		sun.shadow.needsUpdate = true;
	}
	function render(route: RoadRoute, distance: number) {
		const p = drivePose(route, distance);
		camera.position.set(p.x, p.z + 1.6, -p.y);
		camera.lookAt(p.x + p.dx, p.z + 1.6 + p.dz, -p.y - p.dy);
		sky.position.copy(camera.position);
		// Static scenery: keep the shadow projection fixed until we move 10 m.
		if (camera.position.distanceToSquared(sun.target.position) > 100) {
			sun.target.position.copy(camera.position);
			sun.position.copy(camera.position);
			sun.position.x -= 56;
			sun.position.y += 84;
			sun.position.z -= 42;
			sun.shadow.needsUpdate = true;
		}
		renderer.render(scene, camera);
	}
	function destroy() {
		canvas.remove();
		const used = new Set<Material>();
		const geometries = new Set<BufferGeometry>();
		scene.traverse((mesh) => {
			if (!(mesh instanceof Mesh)) return;
			geometries.add(mesh.geometry);
			if (mesh instanceof InstancedMesh) mesh.dispose();
			used.add(mesh.material);
		});
		for (const geometry of geometries) geometry.dispose();
		for (const material of used) {
			for (const t of Object.values(material))
				if (t instanceof Texture) textures.add(t);
			material.dispose();
		}
		for (const t of textures) {
			t.dispose();
			if (typeof ImageBitmap !== "undefined" && t.image instanceof ImageBitmap)
				t.image.close();
		}
		sun.shadow.dispose();
		renderer.dispose();
	}
	try {
		const files = new Set(
			routes.flatMap((route) =>
				route.prefetch.flatMap((segment) =>
					segment.uris.filter((uri) => uri.startsWith("models/tiles/")),
				),
			),
		);
		if (!files.size) throw new Error("路线缺少驾驶模型");
		const results = await Promise.allSettled([terrainUrl, ...files].map(load));
		signal.throwIfAborted();
		for (const result of results)
			if (result.status === "rejected") throw result.reason;
		const forest = woodlands(scene, signal, (map) => {
			textures.add(map);
			renderer.initTexture(map);
		});
		resize("high");
		// Upload in short tasks while the worker is scattering the forest. Otherwise
		// all mipmap chains are built synchronously on the first visible draw.
		async function uploadMaps() {
			let start = performance.now();
			for (const texture of [...textures]) {
				signal.throwIfAborted();
				renderer.initTexture(texture);
				if (performance.now() - start > 4) {
					await new Promise((resolve) => setTimeout(resolve, 0));
					start = performance.now();
				}
			}
		}
		const [trees] = await Promise.all([
			forest,
			renderer.compileAsync(scene, camera),
			uploadMaps(),
		]);
		signal.throwIfAborted();
		scene.add(trees);
		await renderer.compileAsync(scene, camera);
		for (const route of routes) {
			await new Promise((resolve) => setTimeout(resolve, 0));
			signal.throwIfAborted();
			render(route, 0);
		}
		container.append(canvas);
		return { canvas, render, resize, destroy };
	} catch (error) {
		destroy();
		throw error;
	} finally {
		decoder.dispose();
	}
}
