"""沿路线行进方向布置三角警告标志，坐标采用 ENU 米制。"""
import math
import numpy as np

from road_geometry import along_distance


def warning_signs(base, width, kinds, height):
    distances = along_distance(base)
    tangent = np.gradient(base[:, :2], axis=0)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1)[:, None], 1e-8)
    right = tangent[:, [1, 0]] * [1, -1]
    bends = []
    for i in range(8, len(base) - 8, 8):
        if kinds[i] != "surface" or (bends and distances[i] - distances[bends[-1][0]] < 58):
            continue
        a = base[i, :2] - base[i - 6, :2]
        b = base[i + 6, :2] - base[i, :2]
        angle = math.atan2(a[0] * b[1] - a[1] * b[0], a @ b)
        if abs(angle) >= .13:
            bends.append((i, "left" if angle > 0 else "right"))

    for j, (i, turn) in enumerate(bends):
        # 只在同一露天路段内预告连续弯路或前方的高切坡。
        kind = turn
        # 同一长弯可能包含多个采样点，按实际转向变化识别连续弯路。
        previous, direction = i, turn
        for end, other in bends[j + 1:]:
            if distances[end] - distances[previous] >= 200 or "tunnel" in kinds[previous:end + 1]:
                break
            if direction != other and other == turn:
                kind = "winding"
                break
            previous, direction = end, other
        stop = np.searchsorted(distances, distances[i] + 35)
        section = slice(i, stop)
        if all(k == "surface" for k in kinds[section]):
            for side, name in ((1, "rock-right"), (-1, "rock-left")):
                edge = base[section, :2] + right[section] * side * (width / 2 + .8)
                if np.median(height(*edge.T) - base[section, 2]) > 2.5:
                    kind = name
                    break

        # 干道车速更高，提前一段距离。以车道上游视点确定牌面朝向。
        index = np.searchsorted(distances, distances[i] - (15 if width >= 9 else 0))
        if any(k != "surface" for k in kinds[index:i + 1]):
            index = i
        p = base[index]
        pole = p[:2] + right[index] * (width / 2 + .39)
        back = np.searchsorted(distances, distances[index] - 18)
        view = base[back, :2] + right[back] * 1.5
        forward = pole - view if back < index else tangent[index].copy()
        forward /= np.linalg.norm(forward)
        yield np.r_[pole, p[2]], forward, kind


def symbol(kind):
    # 以三角形边长为单位，原点在底边中心，横轴为驾驶员视野右侧。
    if kind == "winding":
        return [[(-.075,.135), (.04,.135), (.04,.21), (.18,.295),
                 (-.025,.425), (.065,.49), (.005,.585), (-.22,.425),
                 (-.025,.295), (-.075,.26)]]
    if kind.startswith("rock-"):
        shapes = [[(.006,.596), (.275,.135), (.104,.135), (.028,.29),
                   (.062,.37), (-.016,.47)]]
        for x, y, r in [(-.045,.4,.041), (-.115,.285,.045), (-.007,.22,.035),
                        (-.195,.17,.037), (-.075,.16,.024)]:
            shapes.append([(x + r * math.cos(a), y + r * math.sin(a))
                           for a in np.arange(7) * math.tau / 7])
    else:
        shapes = [[(-.155,.135), (-.045,.135), (-.045,.265), (.048,.36),
                   (.108,.303), (.108,.512), (-.099,.512), (-.035,.443),
                   (-.155,.317)]]
    if kind.endswith("left"):
        return [[(-x, y) for x, y in polygon] for polygon in shapes]
    return shapes


def sign_mesh(pole, forward, kind):
    """圆角黄底黑边、黑色图案和金属背板。牌面外缘留在 0.8 米开挖范围内。"""
    across = np.array([forward[1], -forward[0]])
    origin = pole + np.r_[-.24 * across - .05 * forward, 1.55]
    size = 1.15

    def face(points, depth):
        xy = np.asarray(points)
        # 统一法向朝向来车，镜像左右图案也保持绕序。
        if np.sum(xy[:, 0] * (np.roll(xy[:, 1], -1) - np.roll(xy[:, 1], 1))) < 0:
            xy = xy[::-1]
        return [tuple(origin + np.r_[size * x * across - depth * forward, size * y])
                for x, y in xy]

    def triangle(inset, depth):
        points = []
        radius = .07
        for x, y, start in ((-.5 + math.sqrt(3)*radius, radius, 150),
                            (.5 - math.sqrt(3)*radius, radius, 270),
                            (0, math.sqrt(3)/2 - 2*radius, 30)):
            for angle in np.radians(np.linspace(start, start + 120, 7)):
                points.append((x + (radius - inset)*math.cos(angle),
                               y + (radius - inset)*math.sin(angle)))
        return face(points, depth)

    outer = triangle(0, .035)
    back = triangle(0, 0)
    yield "steel", back[::-1]
    for i in range(len(outer)):
        yield "steel", [back[i-1], back[i], outer[i], outer[i-1]]
    yield "sign-yellow", outer
    yield "sign-black", triangle(.012, .041)
    yield "sign-yellow", triangle(.062, .047)
    for polygon in symbol(kind):
        yield "sign-black", face(polygon, .053)
