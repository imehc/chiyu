/** 页面与 Cesium 场景之间的接口，不向页面暴露引擎对象。 */
export type RoadQuality = "high" | "standard" | "low";

export type RoadScenePhase =
	| "loading"
	| "ready"
	| "roaming"
	| "paused"
	| "buffering"
	| "error";

export interface RoadRouteSummary {
	id: string;
	name: string;
	/** 路线全长，单位米。 */
	length: number;
	speedKph: number;
}

export interface RoadSceneState {
	phase: RoadScenePhase;
	stage: string;
	loading: {
		completed: number;
		total: number;
		pending: number;
		processing: number;
	};
	routes: RoadRouteSummary[];
	routeId: string | null;
	/** 已行驶里程，单位米。 */
	distance: number;
	speedKph: number;
	multiplier: number;
	/** 路线进度，范围 0..1。 */
	progress: number;
	quality: RoadQuality;
	imagery: "online" | "local";
}

export interface RoadSceneController {
	start(routeId: string): void;
	pause(): void;
	resume(): void;
	/** 定位到路线比例 0..1，保留当前暂停状态。 */
	seek(progress: number): void;
	stop(): void;
	setSpeed(multiplier: number): void;
	resetView(): void;
	setQuality(quality: RoadQuality): void;
	destroy(): void;
}

export interface RoadSceneOptions {
	manifestUrl?: string;
	signal?: AbortSignal;
	onState(state: RoadSceneState): void;
	onError(message: string): void;
}
