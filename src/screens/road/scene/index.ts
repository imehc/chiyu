import {
	Cartesian2,
	Cartesian3,
	Cesium3DTileset,
	Math as CesiumMath,
	CesiumTerrainProvider,
	ClippingPolygon,
	ClippingPolygonCollection,
	Color,
	Credit,
	EasingFunction,
	EllipsoidTerrainProvider,
	HeadingPitchRange,
	JulianDate,
	Matrix4,
	PerspectiveFrustum,
	Rectangle,
	ShadowMode,
	Transforms,
	UrlTemplateImageryProvider,
	Viewer,
	WebMercatorTilingScheme,
} from "cesium";
import "cesium/Build/Cesium/Widgets/widgets.css";
import {
	advanceDistance,
	drivePose,
	driveSpeed,
	drivingRoute,
	type RoadRoute,
	sampleRoute,
	validateRoute,
} from "../roam/route";
import type {
	RoadSceneController,
	RoadSceneOptions,
	RoadSceneState,
} from "../types";

interface RegionManifest {
	version: number;
	name: string;
	origin: [number, number, number];
	terrain: { url: string };
	imagery: {
		url: string;
		bounds: [number, number, number, number];
		minLevel: number;
		maxLevel: number;
	};
	models: { url: string };
	surfaceModels?: { url: string };
	vegetationModels?: { url: string };
	onlineImagery?: { url: string; maxLevel: number };
	routes: string[];
	credits: string[];
}

/** 按区域清单加载资源，在线影像不可用时回退到本地。 */
export async function createRoadScene(
	container: HTMLDivElement,
	options: RoadSceneOptions,
): Promise<RoadSceneController> {
	const manifestUrl = new URL(
		options.manifestUrl ??
			`${import.meta.env.BASE_URL}road/wulong/manifest.json`,
		window.location.href,
	);
	Object.assign(window, {
		CESIUM_BASE_URL: new URL(
			`${import.meta.env.BASE_URL}cesium/`,
			window.location.href,
		).href,
	});
	const abort = new AbortController();
	let disposed = false;
	let viewer: Viewer | undefined;
	let observer: ResizeObserver | undefined;
	let frameTime = performance.now();
	let lastPublish = 0;
	let model: Cesium3DTileset | undefined;
	let surfaceModel: Cesium3DTileset | undefined;
	let vegetationModel: Cesium3DTileset | undefined;
	let activeRoute: RoadRoute | undefined;
	let savedView:
		| {
				position: Cartesian3;
				direction: Cartesian3;
				up: Cartesian3;
				fov: number;
				near: number;
		  }
		| undefined;
	let drive:
		| Awaited<ReturnType<typeof import("./drive").prepareDrive>>
		| undefined;
	let driving = false;
	let driveFrame = 0;
	let ramp = 0;
	let waitingForDrive = false;
	let transform = Matrix4.clone(Matrix4.IDENTITY);
	let inverseTransform = Matrix4.clone(Matrix4.IDENTITY);
	let routes: RoadRoute[] = [];
	const removers: Array<() => void> = [];
	const prefetched = new Set<string>();
	const prefetching = new Map<
		string,
		{ controller: AbortController; promise: Promise<void> }
	>();
	let bufferedSince = 0;
	let startingCamera = false;
	let roamingProfile = false;
	let startGeneration = 0;
	let lastShadowSampleAt = 0;
	let lastShadowState: boolean | undefined;
	let viewFlight:
		| { start: number; duration: number; fromFov: number; toFov: number }
		| undefined;
	let fatalError: Error | undefined;
	const state: RoadSceneState = {
		phase: "loading",
		stage: "读取本地区域数据",
		loading: { completed: 0, total: 1, pending: 0, processing: 0 },
		routes: [],
		routeId: null,
		distance: 0,
		speedKph: 0,
		multiplier: 1,
		progress: 0,
		quality: "high",
		imagery: "local",
	};
	function publish(force = true) {
		if (disposed) return;
		const now = performance.now();
		if (!force && now - lastPublish < 160) return;
		lastPublish = now;
		options.onState({
			...state,
			loading: { ...state.loading },
			routes: [...state.routes],
		});
	}
	function assertAlive() {
		if (disposed || abort.signal.aborted)
			throw new DOMException("已取消加载", "AbortError");
	}
	function cancelPrefetch() {
		for (const request of prefetching.values()) request.controller.abort();
		prefetching.clear();
	}
	function destroy() {
		if (disposed) return;
		disposed = true;
		abort.abort();
		cancelAnimationFrame(driveFrame);
		drive?.destroy();
		cancelPrefetch();
		observer?.disconnect();
		for (const remove of removers.splice(0)) remove();
		if (viewer && !viewer.isDestroyed()) viewer.destroy();
		if (model && !model.isDestroyed()) model.destroy();
		if (surfaceModel && !surfaceModel.isDestroyed()) surfaceModel.destroy();
		if (vegetationModel && !vegetationModel.isDestroyed())
			vegetationModel.destroy();
	}
	options.signal?.addEventListener("abort", destroy, { once: true });
	removers.push(() => options.signal?.removeEventListener("abort", destroy));
	if (options.signal?.aborted) destroy();
	async function readJson<T>(url: URL): Promise<T> {
		const response = await fetch(url, { signal: abort.signal });
		if (!response.ok)
			throw new Error(`本地资源无法读取：${url.pathname} (${response.status})`);
		return response.json() as Promise<T>;
	}
	function fail(message: string) {
		if (disposed) return;
		fatalError = new Error(message);
		state.phase = "error";
		state.stage = message;
		publish();
		// 瓦片错误可能发生在场景遍历中，当前帧结束后再释放资源。
		queueMicrotask(() => {
			if (!disposed) {
				options.onError(message);
				destroy();
			}
		});
	}
	try {
		assertAlive();
		publish();
		const manifest = await readJson<RegionManifest>(manifestUrl);
		assertAlive();
		viewer = new Viewer(container, {
			showRenderLoopErrors: false,
			// 高分屏按设备像素绘制，避免漫游时护栏和标线被低分辨率画布模糊。
			useBrowserRecommendedResolution: false,
			msaaSamples: 4,
			scene3DOnly: true,
			baseLayer: false,
			baseLayerPicker: false,
			geocoder: false,
			terrainProvider: new EllipsoidTerrainProvider(),
			animation: false,
			timeline: false,
			homeButton: false,
			sceneModePicker: false,
			fullscreenButton: false,
			navigationHelpButton: false,
			selectionIndicator: false,
			infoBox: false,
			shadows: false,
			requestRenderMode: true,
			maximumRenderTimeChange: Number.POSITIVE_INFINITY,
			shouldAnimate: false,
		});
		const v = viewer;
		const scene = v.scene;
		removers.push(
			scene.renderError.addEventListener((_scene: unknown, error: Error) => {
				fail(`三维场景无法绘制：${error.message}`);
			}),
		);
		if (!ClippingPolygonCollection.isSupported(scene)) {
			throw new Error("道路场景需要支持 WebGL2 的桌面浏览器");
		}
		v.clock.currentTime = JulianDate.fromIso8601("2026-06-13T06:30:00Z");
		scene.backgroundColor = Color.fromCssColorString("#b9cddd");
		scene.globe.baseColor = Color.fromCssColorString("#5c6853");
		scene.globe.enableLighting = true;
		scene.globe.depthTestAgainstTerrain = true;
		scene.globe.shadows = ShadowMode.ENABLED;
		scene.globe.maximumScreenSpaceError = 5;
		scene.globe.tileCacheSize = 80;
		scene.highDynamicRange = false;
		// 轻雾只用于拉开远山层次，避免近景道路和植被被灰雾冲淡。
		scene.fog.density = 0.000018;
		scene.fog.minimumBrightness = 0.72;
		scene.postProcessStages.fxaa.enabled = false;
		scene.shadowMap.size = 1024;
		// 限制阴影范围，避免全区域阴影贴图造成山体条纹。
		scene.shadowMap.maximumDistance = 180;
		scene.shadowMap.darkness = 0.55;
		scene.shadowMap.softShadows = true;
		const inputs = scene.screenSpaceCameraController;
		inputs.minimumZoomDistance = 40;
		inputs.maximumZoomDistance = 12000;
		inputs.enableCollisionDetection = true;
		const origin = Cartesian3.fromDegrees(...manifest.origin);
		transform = Transforms.eastNorthUpToFixedFrame(origin);
		inverseTransform = Matrix4.inverseTransformation(transform, new Matrix4());
		state.stage = "读取地形索引与漫游路线";
		state.loading = {
			completed: 0,
			total: manifest.routes.length + 1,
			pending: 0,
			processing: 0,
		};
		publish();
		async function countLoaded<T>(promise: Promise<T>) {
			const resource = await promise;
			assertAlive();
			state.loading.completed++;
			publish();
			return resource;
		}
		const terrainUrl = new URL(manifest.terrain.url, manifestUrl);
		const [terrain, loadedRoutes] = await Promise.all([
			countLoaded(
				CesiumTerrainProvider.fromUrl(terrainUrl.href, {
					requestVertexNormals: true,
				}),
			),
			Promise.all(
				manifest.routes.map((uri) =>
					countLoaded(readJson<RoadRoute>(new URL(uri, manifestUrl))),
				),
			),
		]);
		for (const route of loadedRoutes) validateRoute(route);
		routes = loadedRoutes.map(drivingRoute);
		for (const route of routes) driveSpeed(route, 0);
		const imagery = manifest.imagery;
		const localImagery = new UrlTemplateImageryProvider({
			url: new URL(imagery.url, manifestUrl).href,
			tilingScheme: new WebMercatorTilingScheme(),
			rectangle: Rectangle.fromDegrees(...imagery.bounds),
			minimumLevel: imagery.minLevel,
			maximumLevel: imagery.maxLevel,
			credit: "Contains modified Copernicus Sentinel data (2025)",
		});
		for (const credit of manifest.credits) {
			v.cesiumWidget.creditDisplay.addStaticCredit(
				new Credit(
					credit.replace(
						/[&<>"']/g,
						(c) =>
							({
								"&": "&amp;",
								"<": "&lt;",
								">": "&gt;",
								'"': "&quot;",
								"'": "&#39;",
							})[c] ?? c,
					),
					true,
				),
			);
		}
		assertAlive();
		state.routes = routes.map(({ id, name, length, speedKph }) => ({
			id,
			name,
			length,
			speedKph,
		}));
		const heights = routes.flatMap((route) =>
			route.points.map((point) => point.z),
		);
		const centreHeight =
			heights.reduce((sum, height) => sum + height, 0) / heights.length;
		const centre = Matrix4.multiplyByPoint(
			transform,
			new Cartesian3(0, 0, centreHeight),
			new Cartesian3(),
		);
		function resetView(immediate = false) {
			const current = snapshotView();
			v.camera.lookAt(centre, new HeadingPitchRange(0.25, -0.72, 5700));
			v.camera.lookAtTransform(Matrix4.IDENTITY);
			if (v.camera.frustum instanceof PerspectiveFrustum) {
				v.camera.frustum.fov = CesiumMath.toRadians(60);
				v.camera.frustum.near = 1;
			}
			if (!immediate) {
				const destination = snapshotView();
				applyView(current);
				transitionTo(destination, trimTiles);
			}
			scene.requestRender();
		}
		resetView(true);
		v.terrainProvider = terrain;
		v.imageryLayers.addImageryProvider(localImagery);
		const regionLoads = [
			manifest.models,
			manifest.surfaceModels,
			manifest.vegetationModels,
		].filter(Boolean).length;
		state.stage = "读取道路、地表与植被索引";
		state.loading = {
			completed: 0,
			total: regionLoads,
			pending: 0,
			processing: 0,
		};
		publish();
		const mib = 1024 * 1024;
		const roadOptions = {
			maximumScreenSpaceError: 64,
			dynamicScreenSpaceError: false,
			cacheBytes: 144 * mib,
			maximumCacheOverflowBytes: 48 * mib,
			skipLevelOfDetail: false,
			shadows: ShadowMode.ENABLED,
			cullRequestsWhileMoving: false,
			preloadFlightDestinations: true,
			foveatedScreenSpaceError: false,
		};
		async function loadTileset(
			asset: { url: string },
			config: typeof roadOptions & {
				asynchronouslyLoadImagery?: boolean;
			},
			label: string,
		) {
			const target = await Cesium3DTileset.fromUrl(
				new URL(asset.url, manifestUrl).href,
				config,
			);
			if (disposed) {
				target.destroy();
				assertAlive();
			}
			configureLighting(target);
			removers.push(
				target.tileFailed.addEventListener(({ message }: { message: string }) =>
					fail(`${label}瓦片加载失败：${message}`),
				),
			);
			return target;
		}
		function configureLighting(target: Cesium3DTileset) {
			// 天空漫反射补亮垂直岩壁，太阳和环境反射保留材质高光。
			target.imageBasedLighting.sphericalHarmonicCoefficients = Array.from(
				{ length: 9 },
				(_, index) =>
					index === 0 ? new Cartesian3(1.0, 1.1, 1.25) : new Cartesian3(),
			);
			target.environmentMapManager.brightness = 1.3;
			target.environmentMapManager.groundColor =
				Color.fromCssColorString("#89977c");
			target.environmentMapManager.groundAlbedo = 0.38;
		}
		const [tileset] = await Promise.all([
			countLoaded(loadTileset(manifest.models, roadOptions, "道路")).then(
				(loaded) => {
					model = loaded;
					return loaded;
				},
			),
			manifest.surfaceModels &&
				countLoaded(
					loadTileset(
						manifest.surfaceModels,
						{
							...roadOptions,
							asynchronouslyLoadImagery: true,
							cacheBytes: 48 * mib,
							maximumCacheOverflowBytes: 24 * mib,
							shadows: ShadowMode.RECEIVE_ONLY,
						},
						"地表",
					),
				).then((loaded) => {
					surfaceModel = loaded;
				}),
			manifest.vegetationModels &&
				countLoaded(
					loadTileset(
						manifest.vegetationModels,
						{
							...roadOptions,
							maximumScreenSpaceError: 8,
							cacheBytes: 72 * mib,
							maximumCacheOverflowBytes: 24 * mib,
							shadows: ShadowMode.CAST_ONLY,
						},
						"植被",
					),
				).then((loaded) => {
					vegetationModel = loaded;
				}),
		]);
		assertAlive();
		const required = surfaceModel ? [tileset, surfaceModel] : [tileset];
		const rootTiles = new Set<Cesium3DTileset>();
		const workload = new Map<
			Cesium3DTileset,
			{ pending: number; processing: number }
		>();
		let terrainPending = 0;
		function reportWork() {
			state.loading.pending = terrainPending;
			state.loading.processing = 0;
			for (const { pending, processing } of workload.values()) {
				state.loading.pending += pending;
				state.loading.processing += processing;
			}
			publish(
				state.phase === "loading" ||
					state.loading.pending + state.loading.processing === 0,
			);
		}
		function addTileset(target: Cesium3DTileset) {
			removers.push(
				target.loadProgress.addEventListener(
					(pending: number, processing: number) => {
						workload.set(target, { pending, processing });
						reportWork();
					},
				),
			);
			scene.primitives.add(target);
		}
		removers.push(
			scene.globe.tileLoadProgressEvent.addEventListener((count: number) => {
				terrainPending = count;
				reportWork();
			}),
		);
		state.stage = "加载本地影像与首屏道路";
		state.loading = {
			completed: 0,
			total: required.length,
			pending: terrainPending,
			processing: 0,
		};
		publish();
		for (const target of required) {
			const remove = target.tileLoad.addEventListener((tile) => {
				if (tile !== target.root) return;
				rootTiles.add(target);
				state.loading.completed = rootTiles.size;
				publish();
				remove();
			});
			removers.push(remove);
			addTileset(target);
		}
		if (import.meta.env.DEV) {
			Reflect.set(window, "__roadQa", {
				get drive() {
					return drive;
				},
				viewer: v,
				tileset,
				surfaceModel,
				vegetationModel,
				transform,
				state,
			});
			removers.push(() => Reflect.deleteProperty(window, "__roadQa"));
		}
		function enableOnlineImagery() {
			const imagery = manifest.onlineImagery;
			const surface = surfaceModel;
			if (
				!imagery ||
				!surface ||
				new URLSearchParams(window.location.search).has("offline")
			)
				return;
			const online = new UrlTemplateImageryProvider({
				url: `${imagery.url.replace(/\/$/, "")}/tile/{z}/{y}/{x}`,
				tilingScheme: new WebMercatorTilingScheme(),
				maximumLevel: imagery.maxLevel,
				credit: new Credit(
					"Esri, Vantor, Earthstar Geographics, and the GIS User Community",
					true,
				),
			});
			const layer = surface.imageryLayers.addImageryProvider(online);
			state.imagery = "online";
			let failureWindow = 0;
			let failures = 0;
			removers.push(
				online.errorEvent.addEventListener(() => {
					// 一次漫游可能请求数百张影像，零星错误不应永久关闭整个图层。
					const now = performance.now();
					if (now - failureWindow > 3000) {
						failureWindow = now;
						failures = 0;
					}
					if (++failures !== 3) return;
					queueMicrotask(() => {
						if (disposed) return;
						surface.imageryLayers.remove(layer);
						state.imagery = "local";
						publish();
						scene.requestRender();
					});
				}),
			);
		}
		// 仅替换核心山体，保留 10 米重叠区和裙边以遮盖接缝。
		const polygon = new ClippingPolygon({
			positions: [
				[-2990, -2990],
				[2990, -2990],
				[2990, 2990],
				[-2990, 2990],
			].map(([x, y]) =>
				Matrix4.multiplyByPoint(
					transform,
					new Cartesian3(x, y, centreHeight),
					new Cartesian3(),
				),
			),
		});
		await new Promise<void>((resolve, reject) => {
			const timeout = window.setTimeout(
				() => finish(new Error("本地模型加载超时，请检查瓦片文件并重试")),
				120000,
			);
			const removeLoaded = scene.postRender.addEventListener(() => {
				if (rootTiles.size === required.length && scene.globe.tilesLoaded)
					finish();
			});
			const onAbort = () =>
				finish(new DOMException("已取消加载", "AbortError"));
			abort.signal.addEventListener("abort", onAbort, { once: true });
			function finish(error?: Error) {
				window.clearTimeout(timeout);
				removeLoaded();
				abort.signal.removeEventListener("abort", onAbort);
				if (error) reject(error);
				else resolve();
			}
			scene.requestRender();
		});
		assertAlive();
		scene.globe.clippingPolygons = new ClippingPolygonCollection({
			polygons: [polygon],
		});
		state.loading.total = 0;
		state.loading.completed = 0;
		if (vegetationModel) addTileset(vegetationModel);
		const removeFirstFrame = scene.postRender.addEventListener(() => {
			removeFirstFrame();
			enableOnlineImagery();
			publish();
			scene.requestRender();
		});
		removers.push(removeFirstFrame);
		// Use the same cut terrain as the overview; all levels share its geometry.
		const terrainGlb = surfaceModel?.root.content?.url;
		async function preloadDrive(terrainUrl: string) {
			const controller = new AbortController();
			const cancel = () => controller.abort();
			abort.signal.addEventListener("abort", cancel, { once: true });
			const timeout = window.setTimeout(cancel, 15000);
			const { signal } = controller;
			const ready = import("./drive").then(async ({ prepareDrive }) => {
				signal.throwIfAborted();
				const loaded = await prepareDrive(
					container,
					manifestUrl,
					terrainUrl,
					loadedRoutes,
					signal,
				);
				if (signal.aborted) loaded.destroy();
				else drive = loaded;
			});
			try {
				// External GLTF texture loads can outlive the fetch signal.
				await Promise.race([
					ready,
					new Promise((_, reject) =>
						signal.addEventListener("abort", () => reject(signal.reason), {
							once: true,
						}),
					),
				]);
			} catch (error) {
				if (!disposed) console.warn("驾驶场景不可用，保留 Cesium 漫游", error);
			} finally {
				window.clearTimeout(timeout);
				abort.signal.removeEventListener("abort", cancel);
			}
		}
		const driveReady = terrainGlb
			? preloadDrive(terrainGlb)
			: Promise.resolve();
		observer = new ResizeObserver(() => {
			if (drive && driving && activeRoute) {
				drive.resize(state.quality);
				drive.render(activeRoute, state.distance);
				return;
			}
			v.resize();
			scene.requestRender();
		});
		observer.observe(container);
		function snapshotView() {
			return {
				position: Cartesian3.clone(v.camera.positionWC),
				direction: Cartesian3.clone(v.camera.directionWC),
				up: Cartesian3.clone(v.camera.upWC),
				fov:
					v.camera.frustum instanceof PerspectiveFrustum
						? (v.camera.frustum.fov ?? CesiumMath.toRadians(60))
						: CesiumMath.toRadians(60),
				near:
					v.camera.frustum instanceof PerspectiveFrustum
						? v.camera.frustum.near
						: 1,
			};
		}
		let lastLegalView = snapshotView();
		function updateShadows(force = false) {
			let enabled: boolean;
			if (roamingProfile && activeRoute) {
				// 驾驶视角固定在路面上方，不必逐帧反查地球表面高度。
				enabled =
					state.quality !== "low" &&
					sampleRoute(activeRoute, state.distance).kind !== "tunnel";
			} else {
				const now = performance.now();
				if (!force && now - lastShadowSampleAt < 160) return;
				lastShadowSampleAt = now;
				const camera = v.camera.positionCartographic;
				const ground = scene.globe.getHeight(camera) ?? centreHeight;
				const height = camera.height - ground;
				enabled =
					state.quality !== "low" &&
					!(roamingProfile && viewFlight) &&
					height < (scene.shadowMap.enabled ? 240 : 180);
			}
			if (enabled !== lastShadowState || scene.shadowMap.enabled !== enabled) {
				lastShadowState = enabled;
				scene.shadowMap.enabled = enabled;
				scene.requestRender();
			}
		}
		function setRoamingProfile(enabled: boolean) {
			roamingProfile = enabled;
			for (const target of [tileset, surfaceModel, vegetationModel]) {
				if (!target) continue;
				target.maximumScreenSpaceError = enabled
					? target === vegetationModel
						? 14
						: target === surfaceModel
							? 10
							: 12
					: state.quality === "high"
						? 8
						: state.quality === "standard"
							? 12
							: 24;
			}
			scene.globe.maximumScreenSpaceError = enabled
				? 5
				: state.quality === "high"
					? 4
					: state.quality === "standard"
						? 5
						: 7;
			updateShadows(true);
			scene.requestRender();
		}

		function applyView(view: ReturnType<typeof snapshotView>) {
			v.camera.setView({
				destination: view.position,
				orientation: { direction: view.direction, up: view.up },
			});
			if (v.camera.frustum instanceof PerspectiveFrustum) {
				v.camera.frustum.fov = view.fov;
				v.camera.frustum.near = view.near;
			}
		}
		function transitionTo(
			view: ReturnType<typeof snapshotView>,
			complete?: () => void,
		) {
			v.camera.cancelFlight();
			const flight = {
				start: performance.now(),
				duration: 1800,
				fromFov: snapshotView().fov,
				toFov: view.fov,
			};
			viewFlight = flight;
			if (v.camera.frustum instanceof PerspectiveFrustum) {
				v.camera.frustum.near = Math.min(v.camera.frustum.near, view.near);
			}
			v.camera.flyTo({
				destination: view.position,
				orientation: { direction: view.direction, up: view.up },
				duration: flight.duration / 1000,
				easingFunction: EasingFunction.CUBIC_IN_OUT,
				complete: () => {
					if (viewFlight !== flight || disposed) return;
					viewFlight = undefined;
					applyView(view);
					lastLegalView = snapshotView();
					frameTime = performance.now();
					complete?.();
					scene.requestRender();
				},
				cancel: () => {
					if (viewFlight === flight) viewFlight = undefined;
					startingCamera = false;
				},
			});
			scene.requestRender();
		}
		function setVehicleCamera(distance: number) {
			if (!activeRoute) return;
			const point = drivePose(activeRoute, distance);
			const direction = new Cartesian3(point.dx, point.dy, point.dz);
			Cartesian3.normalize(direction, direction);
			const worldDirection = Matrix4.multiplyByPointAsVector(
				transform,
				direction,
				new Cartesian3(),
			);
			v.camera.setView({
				destination: Matrix4.multiplyByPoint(
					transform,
					new Cartesian3(point.x, point.y, point.z + 1.6),
					new Cartesian3(),
				),
				orientation: {
					direction: worldDirection,
					up: Matrix4.multiplyByPointAsVector(
						transform,
						Cartesian3.UNIT_Z,
						new Cartesian3(),
					),
				},
			});
			if (v.camera.frustum instanceof PerspectiveFrustum) {
				// 较自然的车辆视野减少广角边缘拉伸，支路与护栏不变形。
				v.camera.frustum.fov = CesiumMath.toRadians(62);
				v.camera.frustum.near = 0.15;
			}
		}
		function prefetchAhead(
			distance = state.distance,
			route = activeRoute,
			horizon = 420,
		) {
			if (!route || prefetching.size >= 8) return Promise.resolve();
			const tasks: Promise<void>[] = [];
			for (const segment of route.prefetch) {
				if (segment.end <= distance || segment.start > distance + horizon)
					continue;
				for (const uri of segment.uris) {
					if (prefetching.size >= 8) break;
					if (!uri.startsWith("models/tiles/")) continue;
					const url = new URL(uri, manifestUrl).href;
					if (prefetched.has(url)) continue;
					const current = prefetching.get(url);
					if (current) {
						tasks.push(current.promise);
						continue;
					}
					const controller = new AbortController();
					const promise = fetch(url, {
						signal: controller.signal,
						cache: "force-cache",
						priority: "low",
					})
						.then(async (response) => {
							if (!response.ok) return;
							await response.arrayBuffer();
							prefetched.add(url);
						})
						.catch(() => undefined)
						.finally(() => {
							if (prefetching.get(url)?.controller === controller)
								prefetching.delete(url);
						});
					prefetching.set(url, { controller, promise });
					tasks.push(promise);
				}
			}
			return Promise.all(tasks).then(() => undefined);
		}
		function move(route: RoadRoute, elapsed: number) {
			state.phase = "roaming";
			state.stage = "车辆视角漫游";
			ramp = Math.min(1, ramp + elapsed / 1.25);
			const scale = state.multiplier * ramp * ramp * (3 - 2 * ramp);
			state.distance = advanceDistance(
				route,
				state.distance,
				elapsed,
				scale,
				driveSpeed,
			);
			state.progress = state.distance / route.length;
			state.speedKph = driveSpeed(route, state.distance) * 3.6 * scale;
			if (state.distance >= route.length) {
				state.phase = "paused";
				state.stage = "已到达终点";
				state.speedKph = 0;
			}
		}
		function driveTick(now: number) {
			driveFrame = 0;
			if (!drive || !driving || !activeRoute || state.phase === "paused")
				return;
			const elapsed = Math.max(0, Math.min((now - frameTime) / 1000, 0.05));
			frameTime = now;
			move(activeRoute, elapsed);
			drive.render(activeRoute, state.distance);
			publish(state.progress === 1);
			if (state.progress < 1) driveFrame = requestAnimationFrame(driveTick);
		}
		function runDrive() {
			if (!drive || !activeRoute) return;
			if (!driving) {
				driving = true;
				v.useDefaultRenderLoop = false;
				drive.resize(state.quality);
				drive.canvas.classList.add("is-driving");
			}
			if (state.phase !== "paused") move(activeRoute, 0);
			drive.render(activeRoute, state.distance);
			if (state.phase !== "paused" && !driveFrame) {
				frameTime = performance.now();
				driveFrame = requestAnimationFrame(driveTick);
			}
		}

		removers.push(
			scene.preUpdate.addEventListener(() => {
				if (driving || waitingForDrive) return;
				updateShadows();
				const now = performance.now();
				if (viewFlight) {
					const fraction = EasingFunction.CUBIC_IN_OUT(
						Math.min(1, (now - viewFlight.start) / viewFlight.duration),
					);
					if (v.camera.frustum instanceof PerspectiveFrustum) {
						v.camera.frustum.fov = CesiumMath.lerp(
							viewFlight.fromFov,
							viewFlight.toFov,
							fraction,
						);
					}
					scene.requestRender();
				}
				const elapsed = Math.min((now - frameTime) / 1000, 0.1);
				frameTime = now;
				if (
					(state.phase === "roaming" || state.phase === "buffering") &&
					activeRoute
				) {
					prefetchAhead();
					// 只等待镜头过渡；远处瓦片细化不应反复暂停车辆。
					// REPLACE 保留已加载父级，各层都有相同的道路与隧道空腔。
					if (startingCamera) {
						bufferedSince ||= now;
						state.phase = "buffering";
						state.stage = "等待前方道路细节";
						if (now - bufferedSince > 30000)
							fail("道路细节加载超时，请检查本地资源后重试");
					} else {
						bufferedSince = 0;
						move(activeRoute, elapsed);
						setVehicleCamera(state.distance);
					}
					publish(state.progress === 1);
					scene.requestRender();
				} else if (!activeRoute && !viewFlight && state.phase === "ready") {
					const local = Matrix4.multiplyByPoint(
						inverseTransform,
						v.camera.positionWC,
						new Cartesian3(),
					);
					const ray = v.camera.getPickRay(
						new Cartesian2(
							scene.canvas.clientWidth / 2,
							scene.canvas.clientHeight / 2,
						),
					);
					const direction = ray
						? Matrix4.multiplyByPointAsVector(
								inverseTransform,
								ray.direction,
								new Cartesian3(),
							)
						: undefined;
					const distance =
						direction && direction.z < -0.05
							? (centreHeight - local.z) / direction.z
							: -1;
					const targetLocal =
						direction && distance > 0
							? new Cartesian3(
									local.x + direction.x * distance,
									local.y + direction.y * distance,
									centreHeight,
								)
							: undefined;
					if (
						Math.abs(local.x) > 6200 ||
						Math.abs(local.y) > 6200 ||
						local.z > 9000 ||
						!targetLocal ||
						Math.abs(targetLocal.x) > 3000 ||
						Math.abs(targetLocal.y) > 3000
					) {
						applyView(lastLegalView);
					} else lastLegalView = snapshotView();
				}
			}),
		);
		function trimTiles() {
			setRoamingProfile(false);
			// 在返回目标机位后释放非可见瓦片，避免过渡途中清理后立刻重载。
			for (const target of [tileset, surfaceModel, vegetationModel])
				target?.trimLoadedTiles();
			scene.requestRender();
		}
		function stop(restore = true) {
			if (disposed) return;
			startGeneration++;
			waitingForDrive = false;
			if (driving) {
				cancelAnimationFrame(driveFrame);
				driveFrame = 0;
				driving = false;
				drive?.canvas.classList.remove("is-driving");
				v.useDefaultRenderLoop = true;
				v.resize();
			}
			activeRoute = undefined;
			cancelPrefetch();
			startingCamera = false;
			v.camera.cancelFlight();
			if (!restore) setRoamingProfile(false);
			bufferedSince = 0;
			inputs.enableInputs = true;
			inputs.enableCollisionDetection = true;
			const destination = savedView;
			savedView = undefined;
			if (restore && destination) transitionTo(destination, trimTiles);
			lastLegalView = snapshotView();
			Object.assign(state, {
				phase: "ready",
				stage: "区域浏览",
				routeId: null,
				distance: 0,
				progress: 0,
				speedKph: 0,
			});
			publish();
			scene.requestRender();
		}
		function start(routeId: string) {
			if (disposed || state.phase === "error") return;
			const route = routes.find((candidate) => candidate.id === routeId);
			if (!route) return;
			v.camera.cancelFlight();
			activeRoute = route;
			ramp = 0;
			waitingForDrive = !drive;
			bufferedSince = performance.now();
			startingCamera = !drive;
			inputs.enableInputs = false;
			inputs.enableCollisionDetection = false;
			Object.assign(state, {
				phase: "buffering",
				stage: "预热起步路段",
				routeId,
				distance: 0,
				progress: 0,
				speedKph: 0,
			});
			const generation = ++startGeneration;
			if (drive) {
				runDrive();
				publish();
				return;
			}
			publish();
			void driveReady.then(() => {
				if (disposed || generation !== startGeneration || activeRoute !== route)
					return;
				waitingForDrive = false;
				startingCamera = false;
				if (drive) {
					runDrive();
					publish();
					return;
				}
				savedView ??= snapshotView();
				void prefetchAhead(state.distance, route, 650);
				setRoamingProfile(true);
				const current = snapshotView();
				setVehicleCamera(state.distance);
				if (state.phase === "paused") return;
				startingCamera = true;
				const destination = snapshotView();
				applyView(current);
				transitionTo(destination, () => {
					startingCamera = false;
				});
			});
			scene.requestRender();
		}

		state.phase = "ready";
		state.stage = "区域浏览";
		publish();
		scene.requestRender();
		return {
			start,
			stop,
			destroy,
			seek(progress) {
				if (disposed || !activeRoute || !Number.isFinite(progress)) return;
				v.camera.cancelFlight();
				cancelPrefetch();
				startingCamera = false;
				state.progress = Math.max(0, Math.min(1, progress));
				state.distance = state.progress * activeRoute.length;
				bufferedSince = 0;
				if (state.progress === 1) {
					state.phase = "paused";
					state.stage = "已到达终点";
					state.speedKph = 0;
				} else if (state.phase !== "paused") {
					state.phase = "buffering";
					state.stage = "准备所选路段";
				}
				if (driving) runDrive();
				else if (!waitingForDrive) {
					setVehicleCamera(state.distance);
					void prefetchAhead();
				}
				publish();
				scene.requestRender();
			},
			pause() {
				if (activeRoute) {
					cancelAnimationFrame(driveFrame);
					driveFrame = 0;
					v.camera.cancelFlight();
					startingCamera = false;
					state.phase = "paused";
					state.stage = "已暂停";
					state.speedKph = 0;
					publish();
				}
			},
			resume() {
				if (!activeRoute || state.phase !== "paused") return;
				if (state.distance >= activeRoute.length) {
					start(activeRoute.id);
					return;
				}
				ramp = 0;
				if (driving || waitingForDrive) {
					state.phase = "buffering";
					if (driving) runDrive();
					publish();
					return;
				}
				const current = snapshotView();
				setVehicleCamera(state.distance);
				const destination = snapshotView();
				applyView(current);
				if (Cartesian3.distance(current.position, destination.position) > 0.5) {
					transitionTo(destination, () => {
						startingCamera = false;
					});
					startingCamera = true;
					state.phase = "buffering";
				} else state.phase = "roaming";
				frameTime = performance.now();
				publish();
				scene.requestRender();
			},
			setSpeed(multiplier) {
				if ([0.5, 1, 2].includes(multiplier)) {
					state.multiplier = multiplier;
					publish();
				}
			},
			resetView() {
				stop(false);
				resetView();
				lastLegalView = snapshotView();
			},
			setQuality(quality) {
				state.quality = quality;
				if (drive && driving && activeRoute) {
					drive.resize(quality);
					drive.render(activeRoute, state.distance);
				}
				// 非推荐分辨率已包含设备像素比，此处只保留少量降采样，不能再次乘 DPR。
				v.useBrowserRecommendedResolution = quality === "low";
				v.resolutionScale =
					quality === "high" ? 1 : quality === "standard" ? 0.9 : 0.85;
				scene.msaaSamples = quality === "low" ? 2 : 4;
				scene.shadowMap.size = quality === "high" ? 1024 : 768;
				updateShadows();
				setRoamingProfile(roamingProfile);
				for (const target of [tileset, surfaceModel, vegetationModel]) {
					if (!target) continue;
					target.foveatedScreenSpaceError = quality === "low";
					target.foveatedTimeDelay = quality === "low" ? 0.1 : 0;
				}
				publish();
				scene.requestRender();
			},
		};
	} catch (error) {
		const message =
			error instanceof Error ? error.message : "道路场景初始化失败";
		if (!disposed) fail(message);
		destroy();
		throw fatalError ?? error;
	}
}
