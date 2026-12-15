import {
	BackSide,
	BoxGeometry,
	CanvasTexture,
	DataTexture,
	DoubleSide,
	ExtrudeGeometry,
	Group,
	InstancedBufferAttribute,
	InstancedMesh,
	LinearFilter,
	LinearMipmapLinearFilter,
	type Material,
	Mesh,
	MeshBasicMaterial,
	MeshStandardMaterial,
	type Object3D,
	PlaneGeometry,
	RedFormat,
	RepeatWrapping,
	ShaderMaterial,
	Shape,
	Sphere,
	SphereGeometry,
	SRGBColorSpace,
	type Texture,
	Vector3,
} from "three";
import type { RoutePoint } from "../roam/route";
import type { GroundMesh, PlantBlock } from "./woodlands.worker";

function randomStream(seed: number) {
	return () => {
		seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
		return seed / 4294967296;
	};
}

export function grainTexture() {
	const random = randomStream(72);
	const bytes = Uint8Array.from({ length: 256 * 256 }, () => random() * 256);
	const grain = new DataTexture(bytes, 256, 256, RedFormat);
	grain.wrapS = grain.wrapT = RepeatWrapping;
	grain.magFilter = LinearFilter;
	grain.minFilter = LinearMipmapLinearFilter;
	grain.generateMipmaps = true;
	grain.needsUpdate = true;
	return grain;
}

// World-space sampling keeps the detail fixed across tile boundaries. Mipmaps
// average the small grains to neutral grey before they become subpixel.
const surfaceDetail: Record<string, string> = {
	terrain: `
		float m = noiseAt(p * 0.047) + 0.5 * noiseAt(p * 0.19);
		float f = noiseAt(p * 0.62) + 0.72 * noiseAt(p * 2.2) + 0.58 * noiseAt(p * 9.);
		vec3 moss = mix(vec3(.024,.051,.022), vec3(.159,.182,.062), smoothstep(-.32,.55,m));
		diffuseColor.rgb = mix(moss, diffuseColor.rgb, .14) * (.85 + m * .33 + f * .72);`,
	asphalt: `
		float gravel = noiseAt(p * 128.) + .55 * noiseAt(p * 43.);
		float wear = noiseAt(p * .26) * .11 + noiseAt(p * 2.5) * .085;
		float across = abs(vMapUv.x);
		float track = smoothstep(.14,.55, abs(abs(across - 1.85) - .81));
		float shoulder = smoothstep(2.9,4.1,across);
		float nearDetail = 1. - smoothstep(3., 22., distance(cameraPosition, vGround));
		diffuseColor.rgb = mix(vec3(.103,.108,.115), diffuseColor.rgb, .24 * nearDetail);
		diffuseColor.rgb *= .86 + .105 * track + wear + .64 * gravel;
		diffuseColor.rgb *= mix(vec3(1.),vec3(.78,.74,.68),shoulder);`,
	tunnel: `
		float station = dot(vGround - portalOrigin, lampAxis);
		float lamp = pow(.5 + .5 * cos(6.283185 * station), 8.);
		lamp *= 1. - smoothstep(55., 220., distance(cameraPosition,vGround));
		float crown = 1. - smoothstep(.02,.44,abs(vMapUv.x - .5));
		float mottling = noiseAt(vec2(p.x + p.y, vGround.y) * 16.);
		float side = min(vMapUv.x, 1. - vMapUv.x);
		float paint = 1. - smoothstep(.001,.0025,abs(side - .047));
		diffuseColor.rgb = mix(diffuseColor.rgb, vec3(.085,.195,.18), paint);
		diffuseColor.rgb *= vec3(.62,.66,.72) + lamp * (.12 + crown * .76) + mottling * .13;`,
	"tunnel-asphalt": `
		float station = dot(vGround - portalOrigin, lampAxis);
		float pool = .5 + .5 * cos(6.283185 * station);
		pool *= 1. - smoothstep(55., 220., distance(cameraPosition,vGround));
		float daylight = 1. - smoothstep(0., .24, station);
		diffuseColor.rgb *= vec3(.68,.73,.81) + pool * .20 + daylight * .72 + noiseAt(p * 98.) * .46;`,
	portal: `
		vec3 offset = vGround - portalOrigin;
		float x = abs(dot(offset.xz, normalize(vec2(lampAxis.z, -lampAxis.x))));
		float y = offset.y;
		float depth = length(vec2(x, max(0., y - 2.)));
		float concrete = noiseAt(vec2(x * 12., y * 4.))*.18 + noiseAt(vec2(x,y)*90.)*.26;
		diffuseColor.rgb *= .88 + concrete + smoothstep(0., 1.6, y) * .14;
		if (depth > 5.31 || depth < 4.76) diffuseColor.rgb *= .62;
		if (y < 2.35 && x > 4.79 && x < 5.29) {
			float stripe = smoothstep(-.03,.03, sin((y - x) * 10.));
			diffuseColor.rgb = mix(vec3(.022), vec3(.95,.58,.04), stripe) * (1. + concrete);
		}`,
};

interface TunnelLighting {
	origin: Vector3;
	axis: Vector3;
}

export function detailMaterial(
	material: Material,
	grain: Texture,
	lighting?: TunnelLighting,
) {
	material.customProgramCacheKey = () => material.name;
	material.onBeforeCompile = (shader) => {
		shader.uniforms.grain = { value: grain };
		shader.uniforms.portalOrigin = { value: lighting?.origin ?? new Vector3() };
		shader.uniforms.lampAxis = { value: lighting?.axis ?? new Vector3() };
		shader.vertexShader =
			`varying vec3 vGround;\n${shader.vertexShader}`.replace(
				"#include <begin_vertex>",
				"#include <begin_vertex>\nvGround = (modelMatrix * vec4(position,1.)).xyz;",
			);
		shader.fragmentShader = `varying vec3 vGround;
		uniform sampler2D grain;
		uniform vec3 portalOrigin, lampAxis;
		float noiseAt(vec2 uv) { return texture2D(grain, uv / 256.).r - 0.5; }
		${shader.fragmentShader}`.replace(
			"#include <map_fragment>",
			`
			#include <map_fragment>
			vec2 p = vGround.xz;
			${surfaceDetail[material.name]}
		`,
		);
	};
}

// The Wulong bore is straight. Recover the centre from the right lane, then
// follow the same 4.7 m arch and one fixture per 16 samples as the source GLB.
export function tunnelDetails(points: RoutePoint[], grain: Texture) {
	if (points.length < 17) return;
	const a = points[0],
		b = points[points.length - 1];
	const axis = new Vector3(b.x - a.x, b.z - a.z, a.y - b.y);
	const length = axis.length();
	const group = new Group();
	group.rotation.y = Math.atan2(-axis.x, -axis.z);
	group.position.set(a.x, a.z - 0.15, -a.y);
	group.translateX(-1.5);
	const lighting = {
		origin: group.position,
		axis: axis
			.clone()
			.normalize()
			.divideScalar(points[16].distance - a.distance),
	};
	const arch = new Shape();
	arch.moveTo(-5.46, -1);
	arch.lineTo(-5.46, 2);
	arch.absarc(0, 2, 5.46, Math.PI, 0, true);
	arch.lineTo(5.46, -1);
	arch.lineTo(4.64, -1);
	arch.lineTo(4.64, 2);
	arch.absarc(0, 2, 4.64, 0, Math.PI, false);
	arch.lineTo(-4.64, -1);
	arch.closePath();
	const concrete = new MeshStandardMaterial({
		color: 0xbcb9ae,
		roughness: 0.93,
	});
	concrete.name = "portal";
	detailMaterial(concrete, grain, lighting);
	const rim = new Mesh(
		new ExtrudeGeometry(arch, {
			depth: 1.5,
			bevelSize: 0.045,
			bevelThickness: 0.045,
			bevelSegments: 2,
		}),
		concrete,
	);
	rim.position.z = -0.5;
	rim.castShadow = rim.receiveShadow = true;
	group.add(rim);
	const ledge = new BoxGeometry(1.2, 0.38, length);
	const curb = new MeshBasicMaterial({ color: 0x696962 });
	for (const side of [-1, 1]) {
		const base = new Mesh(ledge, curb);
		base.position.set(
			side * 4.15,
			axis.y / 2 - 0.05,
			-Math.hypot(axis.x, axis.z) / 2,
		);
		base.rotation.x = Math.asin(axis.y / length);
		group.add(base);
	}
	return { group, lighting };
}

export function skyDome(grain: Texture) {
	return new Mesh(
		new SphereGeometry(5600, 40, 20),
		new ShaderMaterial({
			side: BackSide,
			depthWrite: false,
			uniforms: { grain: { value: grain } },
			vertexShader: `varying vec3 ray;
		void main(){ray = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);}`,
			fragmentShader: `varying vec3 ray;
		uniform sampler2D grain;
		float n(vec2 p){ return texture2D(grain, p / 256.).r; }
		void main(){
			vec3 dir = normalize(ray);
			float h = max(dir.y,0.);
			float sun = pow(max(0.,dot(dir,normalize(vec3(-.55,.78,-.42)))), 5.);
			vec3 horizon = vec3(.68,.77,.82);
			vec3 sky = mix(horizon, vec3(.105,.31,.61), 1.-exp(-h*3.4)) + sun * vec3(.28,.21,.14);
			vec2 p = dir.xz * 4.6 / (h + .065);
			float cloud = n(p)*.46+n(p*2.21)*.26+n(p*5.1)*.15+n(p*11.)*.08+n(p*25.)*.05;
			sky = mix(sky, vec3(.94,.94,.91), smoothstep(.47,.76,cloud)*smoothstep(.01,.27,h)*.82);
			float ridge = n(dir.xz*7.)*.07+n(dir.xz*23.)*.018+n(dir.xz*86.)*.008;
			sky = mix(vec3(.43,.56,.63),sky,smoothstep(ridge-.026,ridge-.023,dir.y));
			gl_FragColor = vec4(sky,1.);
			#include <colorspace_fragment>
		}`,
		}),
	);
}

function foliageTexture(seed: number) {
	const random = randomStream(seed);
	const canvas = document.createElement("canvas");
	canvas.width = canvas.height = 512;
	const ctx = canvas.getContext("2d");
	if (!ctx) throw new Error("无法创建植被纹理");
	if (seed === 0) {
		for (let i = 0; i < 480; i++) {
			const x = 28 + random() * 456;
			const dx = (x - 256) * 0.29 + (random() - 0.5) * 146;
			const h = (55 + random() ** 2 * 398) * (1 - Math.abs(x - 256) / 328);
			ctx.fillStyle = `hsl(${55 + random() * 35},${24 + random() * 17}%,${14 + random() * 22 + h * 0.035}%)`;
			ctx.beginPath();
			ctx.moveTo(x - 3, 512);
			ctx.quadraticCurveTo(x, 512 - h * 0.76, x + dx, 512 - h);
			ctx.quadraticCurveTo(x + 7, 512 - h * 0.76, x + 4, 512);
			ctx.fill();
		}
		ctx.globalCompositeOperation = "source-atop";
		const shade = ctx.createLinearGradient(0, 230, 0, 512);
		shade.addColorStop(0, "#141b0d00");
		shade.addColorStop(1, "#141b0daa");
		ctx.fillStyle = shade;
		ctx.fillRect(0, 0, 512, 512);
	} else {
		const conifer = seed === 2;
		ctx.fillStyle = "#3e3023";
		ctx.fillRect(251, 82, 10, 430);
		const palette = Array.from(
			{ length: 42 },
			(_, i) => `hsl(${conifer ? 103 : 87},${21 + i / 4}%,${10 + i}%)`,
		);
		const clusters = Array.from({ length: 166 }, (_, i) => {
			const t = 1 - i / 166;
			const width = conifer ? t * 190 : Math.sqrt(1 - (2 * t - 1) ** 2) * 197;
			const x = 256 + (random() - 0.5) * width * 2;
			const y = 49 + t * 372 + (random() - 0.5) * 47;
			const radius = 14 + random() * 40;
			ctx.strokeStyle = "#393126";
			ctx.lineWidth = 1.4;
			ctx.beginPath();
			ctx.moveTo(256, y + 46);
			ctx.quadraticCurveTo(256 + (x - 256) * 0.4, y + 40 * random(), x, y);
			ctx.stroke();
			return { x, y, radius, t };
		});
		for (const { x, y, radius, t } of clusters) {
			const light = (1 - t) * 14 + random() * 11;
			for (let j = 0; j < 185; j++) {
				const a = random() * Math.PI * 2,
					r = random() ** 0.72 * radius;
				const dy = Math.sin(a) * r;
				const l = light + random() * 13 - dy * 0.25;
				ctx.fillStyle = palette[Math.max(0, Math.min(41, Math.floor(l)))];
				ctx.fillRect(
					x + Math.cos(a) * r,
					y + dy * 0.73,
					2 + random() * 6,
					1 + random() * 5,
				);
			}
		}
	}
	const map = new CanvasTexture(canvas);
	map.colorSpace = SRGBColorSpace;
	return map;
}

/** Only send the cut DEM and road triangles, never the renderer or textures. */
export async function woodlands(
	scene: Object3D,
	signal: AbortSignal,
	upload: (map: Texture) => void,
) {
	const ground: GroundMesh[] = [],
		roads: GroundMesh[] = [];
	scene.traverse((mesh) => {
		if (!(mesh instanceof Mesh)) return;
		const name = mesh.material.name;
		if (name !== "terrain" && name !== "asphalt" && name !== "tunnel-asphalt")
			return;
		const { attributes, index } = mesh.geometry;
		(name === "terrain" ? ground : roads).push({
			positions: attributes.position.array,
			indices: index.array,
		});
	});
	const worker = new Worker(new URL("./woodlands.worker.ts", import.meta.url), {
		type: "module",
	});
	let onAbort: () => void;
	const pending = new Promise<PlantBlock[]>((resolve, reject) => {
		onAbort = () => reject(signal.reason);
		signal.addEventListener("abort", onAbort, { once: true });
		worker.onmessage = ({ data }) => resolve(data);
		worker.onerror = (event) => reject(new Error(event.message));
		worker.postMessage({ ground, roads });
	});
	async function makeMaterials() {
		const materials: MeshBasicMaterial[] = [];
		for (const seed of [0, 1, 2]) {
			await new Promise((resolve) => setTimeout(resolve, 0));
			signal.throwIfAborted();
			const map = foliageTexture(seed);
			upload(map);
			materials.push(
				new MeshBasicMaterial({
					map,
					alphaTest: 0.32,
					side: DoubleSide,
					alphaToCoverage: true,
				}),
			);
		}
		return materials;
	}
	const [blocks, materials] = await Promise.all([
		pending,
		makeMaterials(),
	]).finally(() => {
		signal.removeEventListener("abort", onAbort);
		worker.terminate();
	});
	const forest = new Group();
	const geometry = new PlaneGeometry(1, 1).translate(0, 0.47, 0);
	for (const { species, matrices, colors, center, radius } of blocks) {
		const mesh = new InstancedMesh(
			geometry,
			materials[species],
			matrices.length / 16,
		);
		mesh.instanceMatrix.array.set(matrices);
		mesh.instanceColor = new InstancedBufferAttribute(colors, 3);
		mesh.boundingSphere = new Sphere(new Vector3().fromArray(center), radius);
		mesh.castShadow = species !== 0;
		forest.add(mesh);
	}
	return forest;
}
