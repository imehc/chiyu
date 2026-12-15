"""以米为单位处理道路曲线、纵坡和标线，不依赖 Blender。"""

import math

import numpy as np


def along_distance(points):
    points = np.asarray(points, dtype=float)
    if points.ndim != 2 or len(points) < 2:
        raise ValueError("An alignment needs at least two points")
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]


def smooth_guardrail(base, rail):
    """用平滑曲线替换内侧偏移线的折返段，同时返回各截面对应的道路里程。"""
    axis = np.asarray(rail, dtype=float).copy()
    station = along_distance(base)
    forward = np.diff(base[:, :2], axis=0)
    steps = np.diff(axis[:, :2], axis=0)
    folds = np.flatnonzero(np.sum(forward * steps, axis=1) <= 0)
    if not len(folds):
        return axis, station
    margin = np.linalg.norm(axis[0, :2] - base[0, :2])
    for group in np.split(folds, np.flatnonzero(np.diff(folds) > 1) + 1):
        start = max(0, np.searchsorted(station, station[group[0]] - margin) - 1)
        end = min(len(axis) - 1, np.searchsorted(station, station[group[-1] + 1] + margin))
        span = slice(start, end + 1)
        a, b = axis[[start, end], :2]
        tangents = forward[[start, end - 1]]
        tangents /= np.linalg.norm(tangents, axis=1)[:, None]
        # 三次贝塞尔曲线沿进出弯方向相切，按修正后的水平弧长分配高差。
        incoming, outgoing = tangents * np.linalg.norm(b - a) * 0.6
        t = np.linspace(0, 1, end - start + 1)[:, None]
        xy = ((1-t)**3 * a + 3*(1-t)**2*t * (a + incoming)
              + 3*(1-t)*t**2 * (b - outgoing) + t**3 * b)
        distance = along_distance(xy)
        axis[span, :2] = xy
        axis[span, 2] = np.interp(distance, distance[[0, -1]], axis[[start, end], 2])
        station[span] = np.linspace(station[start], station[end], len(xy))
    return axis, station


def roadside_line(base, normals, rails, half_width, lateral, vertical):
    """让路面内缘、边线和路肩沿修正后的护栏走向连续过弯。"""
    line = base.copy()
    line[:, :2] += normals * lateral
    line[:, 2] += vertical
    if lateral == 0:
        return line
    side = 1 if lateral > 0 else -1
    rail, _, directions, changed = rails[side]
    # 沥青与标线在路拱到路缘间插值，外侧设施与护栏保持固定间距。
    ratio = min(1, abs(lateral) / half_width)
    edge = rail[changed] - base[changed]
    edge[:, :2] -= directions[changed] * side * .22
    line[changed] = base[changed] + ratio * edge
    line[changed, :2] += directions[changed] * (lateral - side * half_width * ratio)
    line[changed, 2] += vertical
    return line


def resample_path(points, spacing=5.0):
    """使用局部 Hermite 曲线按弧长重采样，保留端点和发卡弯形状。"""
    points = np.asarray(points, dtype=float)
    if points.ndim != 2 or len(points) < 2 or spacing <= 0:
        raise ValueError("Invalid points or sampling spacing")
    points = points[np.r_[True, np.linalg.norm(np.diff(points, axis=0), axis=1) > 1e-6]]
    if len(points) < 2:
        raise ValueError("Alignment has zero length")
    station = along_distance(points)
    lengths = np.diff(station)
    directions = np.diff(points, axis=0) / lengths[:, None]
    tangents = np.empty_like(points)
    tangents[0], tangents[-1] = directions[0], directions[-1]
    tangents[1:-1] = (
        directions[:-1] * lengths[1:, None]
        + directions[1:] * lengths[:-1, None]
    ) / (lengths[:-1] + lengths[1:])[:, None]
    dense = []
    for i, length in enumerate(lengths):
        count = max(4, math.ceil(length / min(1.0, spacing / 4.0)))
        t = np.linspace(0.0, 1.0, count, endpoint=False)[:, None]
        dense.append(
            (2 * t**3 - 3 * t**2 + 1) * points[i]
            + (t**3 - 2 * t**2 + t) * length * tangents[i]
            + (-2 * t**3 + 3 * t**2) * points[i + 1]
            + (t**3 - t**2) * length * tangents[i + 1]
        )
    dense = np.vstack((*dense, points[-1:]))
    distance = along_distance(dense)
    wanted = np.linspace(0.0, distance[-1], math.ceil(distance[-1] / spacing) + 1)
    result = np.column_stack([np.interp(wanted, distance, dense[:, i]) for i in range(points.shape[1])])
    result[0], result[-1] = points[0], points[-1]
    return result


def _gaussian(values, sigma):
    radius = max(1, math.ceil(sigma * 3))
    x = np.arange(-radius, radius + 1, dtype=float)
    weights = np.exp(-0.5 * (x / max(sigma, 0.1)) ** 2)
    weights /= weights.sum()
    return np.convolve(np.pad(values, radius, mode="edge"), weights, mode="valid")


def round_path_corners(points, max_deviation=1.0, spacing=4.0):
    """在限定偏移内生成相切弯道，固定端点并限制采样间距与转角。"""
    points = np.asarray(points, dtype=float)
    points = points[np.r_[True, np.linalg.norm(np.diff(points, axis=0), axis=1) > 1e-6]]
    if len(points) < 2 or max_deviation <= 0 or spacing <= 0:
        raise ValueError("Invalid corner rounding inputs")
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    directions = np.diff(points, axis=0) / lengths[:, None]
    result = [points[0]]
    def straight(end):
        start = result[-1]
        count = max(1, math.ceil(np.linalg.norm(end-start) / spacing))
        result.extend(start + (end-start)*t for t in np.linspace(0, 1, count+1)[1:])
    for i in range(1, len(points)-1):
        incoming, outgoing = directions[i-1], directions[i]
        angle = math.acos(np.clip(np.dot(incoming, outgoing), -1, 1))
        if angle < 1e-4:
            straight(points[i])
            continue
        trim = min(40.0, .4*lengths[i-1], .4*lengths[i],
                   4*max_deviation / max(abs(math.sin(angle)), .01))
        a, b = points[i]-incoming*trim, points[i]+outgoing*trim
        straight(a)
        count = max(4, math.ceil(2*trim), math.ceil(angle/math.radians(2)))
        for t in np.linspace(0, 1, count+1)[1:]:
            result.append((1-t)**2*a + 2*(1-t)*t*points[i] + t**2*b)
    straight(points[-1])
    result = np.array(result)
    return result[np.r_[True, np.linalg.norm(np.diff(result, axis=0), axis=1) > 1e-6]]


def _pentadiagonal_solver(diagonal, first, second):
    """分解正定五对角矩阵，供纵断面约束求解复用。"""
    n = len(diagonal)
    d, e, f = diagonal.tolist(), first.tolist(), second.tolist()
    l1, l2 = [0.0] * n, [0.0] * n
    for i in range(n):
        if i > 1:
            l2[i] = f[i] / d[i - 2]
        if i:
            l1[i] = (e[i] - (l2[i] * d[i - 2] * l1[i - 1] if i > 1 else 0.0)) / d[i - 1]
        d[i] -= (l1[i] ** 2 * d[i - 1] if i else 0.0) + (l2[i] ** 2 * d[i - 2] if i > 1 else 0.0)
        if d[i] <= 0:
            raise RuntimeError("Vertical profile matrix is not positive definite")

    def solve(rhs):
        y = rhs.tolist()
        for i in range(n):
            y[i] -= (l1[i] * y[i - 1] if i else 0.0) + (l2[i] * y[i - 2] if i > 1 else 0.0)
        x = [y[i] / d[i] for i in range(n)]
        for i in range(n - 1, -1, -1):
            x[i] -= (l1[i + 1] * x[i + 1] if i + 1 < n else 0.0) + (l2[i + 2] * x[i + 2] if i + 2 < n else 0.0)
        return np.asarray(x)

    return solve


def smooth_vertical_profile(
    points, z, max_grade=0.105, vertical_radius=600.0, fixed_interval=None
):
    """用带状 ADMM 求解限制纵坡和曲率的高程，固定端点及隧道区间。"""
    points = np.asarray(points, dtype=float)
    target = np.asarray(z, dtype=float)
    if len(points) != len(target) or len(points) < 3 or max_grade <= 0 or vertical_radius <= 0:
        raise ValueError("Invalid vertical alignment inputs")
    distance = along_distance(points[:, :2])
    ds = np.diff(distance)
    if np.any(ds < 1e-6):
        raise ValueError("Vertical alignment has duplicate stations")
    raw_grade = np.diff(target) / ds
    fixed = np.zeros(len(target), dtype=bool)
    fixed[0] = fixed[-1] = True
    anchors = [(0, len(target) - 1)]
    if fixed_interval is not None:
        a, b = map(int, fixed_interval)
        if not 0 <= a < b < len(target):
            raise ValueError("Invalid fixed interval")
        fixed[a:b + 1] = True
        anchors = [(0, a), (b, len(target) - 1)]
        if np.max(np.abs(raw_grade[a:b])) > max_grade + 1e-7:
            raise ValueError("Fixed tunnel exceeds the specified grade")
    limit = (ds[:-1] + ds[1:]) / (2.0 * vertical_radius)
    fixed_triples = fixed[:-2] & fixed[1:-1] & fixed[2:]
    if np.any(fixed_triples & (np.abs(np.diff(raw_grade)) > limit + 1e-7)):
        raise ValueError("Fixed tunnel is not a valid vertical curve")
    for start, end in anchors:
        if abs(target[end] - target[start]) > max_grade * ds[start:end].sum() + 1e-7:
            raise ValueError("Endpoint rise cannot meet the specified grade")
    seed = _gaussian(target, max(15.0, vertical_radius * max_grade * 0.25) / np.median(ds))
    seed[fixed] = target[fixed]
    n = len(target)
    # 将算子缩放到高程量级，平衡 ADMM 的各项约束。
    # 使纵坡、曲率约束与高程拟合目标保持同一尺度。
    scale = 50.0
    a, b = -scale / ds, scale / ds
    mean = (ds[:-1] + ds[1:]) / 2
    c0 = scale**2 / (mean * ds[:-1])
    c1 = -scale**2 / mean * (1 / ds[:-1] + 1 / ds[1:])
    c2 = scale**2 / (mean * ds[1:])
    bound1 = scale * max_grade
    bound2 = scale**2 / vertical_radius
    rho = 2.0
    diagonal = np.ones(n)
    first, second = np.zeros(n), np.zeros(n)
    diagonal[:-1] += rho * a**2
    diagonal[1:] += rho * b**2
    first[1:] += rho * a * b
    diagonal[:-2] += rho * c0**2
    diagonal[1:-1] += rho * c1**2
    diagonal[2:] += rho * c2**2
    first[1:-1] += rho * c0 * c1
    first[2:] += rho * c1 * c2
    second[2:] += rho * c0 * c2
    anchor_rhs = np.zeros(n)
    for offset, band in ((1, first), (2, second)):
        left, right = np.arange(n - offset), np.arange(offset, n)
        anchor_rhs[left] -= band[right] * fixed[right] * target[right]
        anchor_rhs[right] -= band[right] * fixed[left] * target[left]
        band[right[fixed[left] | fixed[right]]] = 0.0
    diagonal[fixed] = 1.0
    solve = _pentadiagonal_solver(diagonal, first, second)

    def operators(x):
        return a * x[:-1] + b * x[1:], c0 * x[:-2] + c1 * x[1:-1] + c2 * x[2:]

    result = seed.copy()
    op1, op2 = operators(result)
    v1, v2 = np.clip(op1, -bound1, bound1), np.clip(op2, -bound2, bound2)
    u1, u2 = np.zeros(n - 1), np.zeros(n - 2)
    for iteration in range(10000):
        rhs = seed + anchor_rhs
        w1, w2 = rho * (v1 - u1), rho * (v2 - u2)
        rhs[:-1] += a * w1
        rhs[1:] += b * w1
        rhs[:-2] += c0 * w2
        rhs[1:-1] += c1 * w2
        rhs[2:] += c2 * w2
        rhs[fixed] = target[fixed]
        result = solve(rhs)
        op1, op2 = operators(result)
        relaxed1, relaxed2 = 1.6 * op1 - 0.6 * v1, 1.6 * op2 - 0.6 * v2
        v1 = np.clip(relaxed1 + u1, -bound1, bound1)
        v2 = np.clip(relaxed2 + u2, -bound2, bound2)
        u1 += relaxed1 - v1
        u2 += relaxed2 - v2
        if iteration % 20 == 0:
            grade = np.diff(result) / ds
            grade_error = max(0.0, float(np.max(np.abs(grade)) - max_grade))
            curve_error = max(0.0, float(np.max(np.abs(np.diff(grade)) - limit)))
            if grade_error < 1e-6 and curve_error < 1e-7:
                break
    else:
        raise RuntimeError(f"Vertical curve constraints did not converge: grade residual {grade_error:.8g}, curvature residual {curve_error:.8g}; review endpoint/tunnel geometry")
    result[fixed] = target[fixed]
    return result


def metric_mask(points, dash=6.0, gap=9.0, phase=0.0):
    """按实际距离生成标线掩码，不依赖采样点数量。"""
    if dash <= 0 or gap < 0:
        raise ValueError("Invalid marking lengths")
    station = along_distance(points)
    middle = (station[:-1] + station[1:]) / 2.0
    return ((middle + phase) % (dash + gap)) < dash
