/** 距离和位置采用区域局部 ENU 坐标，单位为米。 */
export interface RoutePoint {
	distance: number;
	x: number;
	y: number;
	z: number;
	kind: "surface" | "bridge" | "tunnel";
	speedKph: number;
}

export interface RoadRoute {
	id: string;
	name: string;
	length: number;
	speedKph: number;
	points: RoutePoint[];
	prefetch: Array<{ start: number; end: number; uris: string[] }>;
}

export function validateRoute(route: RoadRoute): void {
	if (!route.id || !route.name || route.points.length < 2) {
		throw new Error("道路轨迹缺少名称或有效采样点");
	}
	let previous = -1;
	for (const point of route.points) {
		if (
			![point.distance, point.x, point.y, point.z, point.speedKph].every(
				Number.isFinite,
			) ||
			point.distance <= previous ||
			point.speedKph <= 0
		) {
			throw new Error(`道路 ${route.name} 的里程或高程无效`);
		}
		previous = point.distance;
	}
	if (
		route.points[0].distance !== 0 ||
		!Number.isFinite(route.length) ||
		route.length <= 0 ||
		Math.abs(previous - route.length) > 0.05
	) {
		throw new Error(`道路 ${route.name} 的起点或总里程无效`);
	}
}

/** 线性插值保持模型车道，避免样条曲线切过发卡弯。 */
export function sampleRoute(route: RoadRoute, distance: number): RoutePoint {
	const target = Math.max(0, Math.min(route.length, distance));
	const points = route.points;
	let low = 0;
	let high = points.length - 1;
	while (low + 1 < high) {
		const middle = (low + high) >>> 1;
		if (points[middle].distance <= target) low = middle;
		else high = middle;
	}
	const a = points[low];
	const b = points[high];
	const fraction = (target - a.distance) / (b.distance - a.distance);
	return {
		distance: target,
		x: a.x + (b.x - a.x) * fraction,
		y: a.y + (b.y - a.y) * fraction,
		z: a.z + (b.z - a.z) * fraction,
		kind: fraction < 0.5 ? a.kind : b.kind,
		speedKph: Math.min(a.speedKph, b.speedKph),
	};
}

/** 车辆停在模型边界之前，保留约两秒的前方路面作为终点背景。 */
export function drivingRoute(source: RoadRoute): RoadRoute {
	const length =
		source.length -
		Math.min(source.length * 0.01, (source.speedKph / 3.6) * 2.5);
	const points = source.points.filter((p) => p.distance < length);
	points.push(sampleRoute(source, length));
	return { ...source, length, points };
}

// 用米而不是帧定义滤波范围，拖动进度条、变速和低帧率下得到同一机位。
export function drivePose(route: RoadRoute, distance: number) {
	const d = Math.max(0, Math.min(route.length, distance));
	const p = sampleRoute(route, d);
	const radius = Math.min(0.85, d, route.length - d);
	const a = sampleRoute(route, d - radius);
	const b = sampleRoute(route, d + radius);
	const x = (a.x + 2 * p.x + b.x) / 4;
	const y = (a.y + 2 * p.y + b.y) / 4;
	const z = (a.z + 2 * p.z + b.z) / 4;
	// 视线重心稍偏前；端点向内平移整个窗口，避免向量缩短至零。
	const span = Math.min(7, route.length);
	const start = Math.max(0, Math.min(d - span * 0.24, route.length - span));
	const back = sampleRoute(route, start);
	const front = sampleRoute(route, start + span);
	const innerBack = sampleRoute(route, start + span * 0.22);
	const innerFront = sampleRoute(route, start + span * 0.78);
	const dx = front.x - back.x + innerFront.x - innerBack.x;
	const dy = front.y - back.y + innerFront.y - innerBack.y;
	const dz = front.z - back.z + innerFront.z - innerBack.z;
	return { x, y, z, dx, dy, dz: dz - Math.hypot(dx, dy) * 0.045 };
}

const profiles = new WeakMap<RoadRoute, Float64Array>();

/** 每米计算一次曲率限速，再从弯心向前后推算制动和加速距离。单位 m/s。 */
function speedProfile(route: RoadRoute) {
	const speeds = new Float64Array(Math.ceil(route.length) + 1);
	for (let i = 0; i < speeds.length; i++) {
		const a = sampleRoute(route, i - 4);
		const b = sampleRoute(route, i);
		const c = sampleRoute(route, i + 4);
		const ax = b.x - a.x,
			ay = b.y - a.y;
		const bx = c.x - b.x,
			by = c.y - b.y;
		const angle = Math.abs(Math.atan2(ax * by - ay * bx, ax * bx + ay * by));
		const curvature = (2 * angle) / Math.max(1, c.distance - a.distance);
		speeds[i] = Math.min(
			b.speedKph / 3.6,
			Math.sqrt(2.5 / Math.max(0.001, curvature)),
		);
	}
	for (let i = speeds.length - 2; i >= 0; i--)
		speeds[i] = Math.min(speeds[i], Math.sqrt(speeds[i + 1] ** 2 + 2 * 2.6));
	for (let i = 1; i < speeds.length; i++)
		speeds[i] = Math.min(speeds[i], Math.sqrt(speeds[i - 1] ** 2 + 2 * 1.8));
	profiles.set(route, speeds);
	return speeds;
}

export function driveSpeed(route: RoadRoute, distance: number) {
	const speeds = profiles.get(route) ?? speedProfile(route);
	const d = Math.max(0, Math.min(route.length, distance));
	const i = Math.min(Math.floor(d), speeds.length - 2);
	const limit = speeds[i] + (speeds[i + 1] - speeds[i]) * (d - i);
	return Math.min(limit, Math.sqrt(2 * 2.2 * (route.length - d)));
}

/** 限制积分步长，使不同帧率下的变速路段保持一致。 */
export function advanceDistance(
	route: RoadRoute,
	distance: number,
	elapsedSeconds: number,
	multiplier: number,
	speed = (route: RoadRoute, distance: number) =>
		sampleRoute(route, distance).speedKph / 3.6,
): number {
	let next = Math.max(0, Math.min(route.length, distance));
	let remaining = Math.max(0, Math.min(elapsedSeconds, 0.1));
	while (remaining > 0.000001 && next < route.length) {
		const step = Math.min(remaining, 1 / 120);
		next = Math.min(
			route.length,
			next + speed(route, next) * multiplier * step,
		);
		remaining -= step;
	}
	return next;
}
