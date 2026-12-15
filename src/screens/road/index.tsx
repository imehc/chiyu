import { createSignal, For, onCleanup, onMount, Show } from "solid-js";
import { createRoadScene } from "./scene";
import type { RoadQuality, RoadSceneController, RoadSceneState } from "./types";
import "./style.css";

const initialState = (): RoadSceneState => ({
	phase: "loading",
	stage: "正在准备山区场景",
	loading: { completed: 0, total: 1, pending: 0, processing: 0 },
	routes: [],
	routeId: null,
	distance: 0,
	speedKph: 0,
	multiplier: 1,
	progress: 0,
	quality: "high",
	imagery: "local",
});

/** 只包含三维画布与漫游控制，不复用业务大屏的布局和缩放。 */
export default function RoadScreen() {
	let container!: HTMLDivElement;
	let scene: RoadSceneController | undefined;
	let abortController: AbortController | undefined;
	let generation = 0;
	let disposed = false;
	const [state, setState] = createSignal(initialState());
	const [selectedRoute, setSelectedRoute] = createSignal("");
	const [initialized, setInitialized] = createSignal(false);
	const [error, setError] = createSignal("");
	const [multiplier, setMultiplier] = createSignal(1);
	const [quality, setQuality] = createSignal<RoadQuality>("high");
	const active = () =>
		state().routeId !== null &&
		["roaming", "paused", "buffering"].includes(state().phase);
	const loading = () => state().phase === "loading";
	const loadingDetail = () => {
		const { pending, processing } = state().loading;
		return pending + processing > 0
			? `待请求 ${pending} · 处理中 ${processing}`
			: "";
	};
	const disabled = () => !initialized() || state().phase === "error";
	const progress = () =>
		Math.round(Math.min(1, Math.max(0, state().progress)) * 100);
	const actionLabel = () => {
		if (state().phase === "paused" && state().progress >= 1) return "重新漫游";
		if (state().phase === "paused") return "继续漫游";
		return active() ? "暂停漫游" : "开始漫游";
	};
	const phaseLabel = () => {
		if (state().phase === "paused" && state().progress >= 1)
			return "已到达终点";
		if (state().phase === "paused") return "已暂停";
		if (state().phase === "buffering") return "正在加载前方道路";
		return active() ? "车辆视角" : "区域浏览";
	};

	const initialize = async () => {
		const current = ++generation;
		abortController?.abort();
		scene?.destroy();
		scene = undefined;
		abortController = new AbortController();
		setInitialized(false);
		setError("");
		setState(initialState());
		try {
			const controller = await createRoadScene(container, {
				manifestUrl: `${import.meta.env.BASE_URL}road/wulong/manifest.json`,
				signal: abortController.signal,
				onState: (next) => {
					if (disposed || current !== generation) return;
					setState(next);
					if (!next.routes.some((item) => item.id === selectedRoute())) {
						setSelectedRoute(next.routes[0]?.id ?? "");
					}
					if (next.routeId) setSelectedRoute(next.routeId);
				},
				onError: (message) => {
					if (disposed || current !== generation) return;
					setError(message);
					setState((previous) => ({ ...previous, phase: "error" }));
					setInitialized(false);
					const failedScene = scene;
					scene = undefined;
					failedScene?.destroy();
				},
			});
			if (disposed || current !== generation || state().phase === "error") {
				controller.destroy();
				return;
			}
			scene = controller;
			controller.setSpeed(multiplier());
			controller.setQuality(quality());
			setInitialized(true);
		} catch (cause) {
			if (disposed || current !== generation) return;
			setError(
				cause instanceof Error ? cause.message : "场景加载失败，请重新尝试",
			);
			setState((previous) => ({ ...previous, phase: "error" }));
		}
	};

	const toggleRoam = () => {
		if (disabled()) return;
		if (state().phase === "paused") scene?.resume();
		else if (active()) scene?.pause();
		else if (selectedRoute()) scene?.start(selectedRoute());
	};
	const stop = () => {
		if (disabled()) return;
		scene?.stop();
	};
	const changeSpeed = (value: number) => {
		if (disabled()) return;
		setMultiplier(value);
		scene?.setSpeed(value);
	};
	const changeQuality = (value: RoadQuality) => {
		if (disabled()) return;
		setQuality(value);
		scene?.setQuality(value);
	};
	const onKeyDown = (event: KeyboardEvent) => {
		if (
			event.ctrlKey ||
			event.metaKey ||
			event.altKey ||
			event.repeat ||
			(event.target instanceof HTMLElement &&
				event.target.closest("input, textarea, select, [contenteditable]"))
		) {
			return;
		}
		if (
			event.code === "Space" &&
			active() &&
			!(event.target instanceof HTMLElement && event.target.closest("button"))
		) {
			event.preventDefault();
			toggleRoam();
		} else if (event.key === "Escape" && active()) {
			stop();
		}
	};

	onMount(() => {
		void initialize();
		window.addEventListener("keydown", onKeyDown);
	});
	onCleanup(() => {
		disposed = true;
		generation++;
		window.removeEventListener("keydown", onKeyDown);
		abortController?.abort();
		abortController = undefined;
		scene?.destroy();
		scene = undefined;
	});

	return (
		<main
			class="road-screen"
			aria-label="武隆山区三维道路"
			aria-busy={loading()}
		>
			<div class="road-scene" ref={container} />
			<Show when={loading()}>
				<div class="road-loading" role="status" aria-live="polite">
					<div class="road-loading-content">
						<span class="road-loading-mark" aria-hidden="true" />
						<p class="road-loading-title">武隆山区</p>
						<p class="road-loading-stage">{state().stage}</p>
						<Show when={state().loading.total > 0}>
							<div class="road-loading-progress">
								<progress
									aria-label={state().stage}
									max={state().loading.total}
									value={state().loading.completed}
								/>
								<span class="road-loading-percent">
									{Math.round(
										(100 * state().loading.completed) / state().loading.total,
									)}
									%
								</span>
							</div>
						</Show>
						<Show when={loadingDetail()}>
							<p class="road-loading-detail">{loadingDetail()} 块瓦片</p>
						</Show>
					</div>
				</div>
			</Show>
			<Show when={state().phase === "error"}>
				<div class="road-error" role="alert">
					<p>道路场景暂时无法加载</p>
					<span>{error() || state().stage}</span>
					<button type="button" onClick={() => void initialize()}>
						重新加载
					</button>
				</div>
			</Show>
			<Show when={!loading() && state().phase !== "error"}>
				<Show when={!active() && loadingDetail()}>
					<div class="road-refinement">场景细化 · {loadingDetail()} 块瓦片</div>
				</Show>
				<Show when={state().phase === "buffering"}>
					<div class="road-refinement" role="status">
						{state().stage}
					</div>
				</Show>
				<section class="road-controls" aria-label="道路漫游控制">
					<select
						class="road-route-control"
						aria-label="漫游路线"
						value={selectedRoute()}
						disabled={disabled() || active()}
						onChange={(event) => setSelectedRoute(event.currentTarget.value)}
					>
						<For each={state().routes}>
							{(item) => (
								<option value={item.id}>
									{item.id === "highway" ? "干道" : "盘山及隧道"}
								</option>
							)}
						</For>
					</select>
					<button
						type="button"
						class="road-primary"
						disabled={disabled() || !selectedRoute()}
						onClick={toggleRoam}
						title="漫游中按空格暂停或继续"
					>
						{actionLabel()}
					</button>
					<button
						type="button"
						disabled={disabled() || !active()}
						onClick={stop}
						title="按 Esc 退出漫游"
					>
						退出
					</button>
					<Show when={active()}>
						<fieldset
							class="road-status-metrics"
							aria-label="漫游状态"
							title={phaseLabel()}
						>
							<span class="road-speed">
								{Math.round(state().speedKph)} km/h
							</span>
							<input
								class="road-seek"
								type="range"
								min="0"
								max="1000"
								step="1"
								value={Math.round(state().progress * 1000)}
								aria-label="漫游路线位置"
								aria-valuetext={`${progress()}%`}
								disabled={disabled()}
								style={{ "--road-progress": `${progress()}%` }}
								onInput={(event) => {
									if (!disabled())
										scene?.seek(Number(event.currentTarget.value) / 1000);
								}}
							/>
							<span class="road-progress">{progress()}%</span>
						</fieldset>
					</Show>
					<button
						class="road-icon-button"
						type="button"
						aria-label="还原视角"
						title="还原视角"
						disabled={disabled()}
						onClick={() => scene?.resetView()}
					>
						<span aria-hidden="true">↺</span>
					</button>
					<details class="road-settings">
						<summary aria-label="更多设置" title="更多设置">
							⋯
						</summary>
						<div class="road-settings-panel">
							<fieldset class="road-speed-control" aria-label="漫游倍率">
								<For each={[0.5, 1, 2]}>
									{(value) => (
										<button
											type="button"
											aria-pressed={multiplier() === value}
											disabled={disabled()}
											onClick={() => changeSpeed(value)}
										>
											{value}×
										</button>
									)}
								</For>
							</fieldset>
							<label class="road-quality-control">
								<span>画质</span>
								<select
									value={quality()}
									disabled={disabled()}
									onChange={(event) =>
										changeQuality(event.currentTarget.value as RoadQuality)
									}
								>
									<option value="high">精细</option>
									<option value="standard">标准</option>
									<option value="low">流畅</option>
								</select>
							</label>
						</div>
					</details>
				</section>
			</Show>
		</main>
	);
}
