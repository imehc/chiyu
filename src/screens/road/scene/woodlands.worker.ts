import { Box3, Matrix4, Sphere, type TypedArray, Vector3 } from "three";

export interface GroundMesh {
	positions: TypedArray;
	indices: TypedArray;
}

export interface PlantBlock {
	species: number;
	matrices: Float32Array;
	colors: Float32Array;
	center: number[];
	radius: number;
}

function triangles(
	meshes: GroundMesh[],
	visit: (a: Vector3, b: Vector3, c: Vector3) => void,
) {
	const a = new Vector3(),
		b = new Vector3(),
		c = new Vector3();
	for (const { positions, indices } of meshes) {
		for (let i = 0; i < indices.length; i += 3) {
			a.fromArray(positions, indices[i] * 3);
			b.fromArray(positions, indices[i + 1] * 3).sub(a);
			c.fromArray(positions, indices[i + 2] * 3).sub(a);
			visit(a, b, c);
		}
	}
}

// Meter cells for grass, conservative four-meter cells for crowns. The wider
// band around the actual road triangles gets denser sampling than distant hills.
function roadMask(roads: GroundMesh[]) {
	const pavement = new Set<number>(),
		crowns = new Set<number>(),
		verge = new Set<number>();
	const key = (x: number, z: number, step: number) =>
		Math.floor(x / step) * 8192 + Math.floor(z / step);
	triangles(roads, (a, b, c) => {
		const n = Math.max(1, Math.ceil(Math.max(b.length(), c.length())));
		for (let i = 0; i <= n; i++)
			for (let j = 0; j <= n - i; j++) {
				const x = a.x + (b.x * i + c.x * j) / n,
					z = a.z + (b.z * i + c.z * j) / n;
				pavement.add(key(x, z, 1));
				crowns.add(key(x, z, 4));
				verge.add(key(x, z, 32));
			}
	});
	function extend(cells: Set<number>, r: number) {
		const result = new Set<number>();
		for (const k of cells)
			for (let i = -r; i <= r; i++)
				for (let j = -r; j <= r; j++) result.add(k + i * 8192 + j);
		return result;
	}
	const close = extend(verge, 1),
		blocked = extend(crowns, 2);
	return {
		near: (x: number, z: number) => close.has(key(x, z, 32)),
		clear(p: Vector3, grass: boolean) {
			if (!grass) return !blocked.has(key(p.x, p.z, 4));
			const k = key(p.x, p.z, 1);
			for (let i = -2; i <= 2; i++)
				for (let j = -2; j <= 2; j++)
					if (pavement.has(k + 8192 * i + j)) return false;
			return true;
		},
	};
}

function scatter(ground: GroundMesh[], roads: GroundMesh[]) {
	let seed = 213;
	const random = () => {
		seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
		return seed / 4294967296;
	};
	const mask = roadMask(roads);
	const blocks = new Map<number, Vector3[]>();
	triangles(ground, (a, b, c) => {
		const area = Math.abs(b.x * c.z - b.z * c.x) * 0.5;
		const near =
			mask.near(a.x, a.z) ||
			mask.near(a.x + b.x, a.z + b.z) ||
			mask.near(a.x + c.x, a.z + c.z);
		const count = Math.floor(random() + area / (near ? 6 : 245));
		for (let j = 0; j < count; j++) {
			let u = random(),
				v = random();
			if (u + v > 1) {
				u = 1 - u;
				v = 1 - v;
			}
			const p = a.clone().addScaledVector(b, u).addScaledVector(c, v);
			const grass = near && random() < 0.79;
			if (!mask.clear(p, grass)) continue;
			const species = grass ? 0 : random() < 0.3 ? 2 : 1;
			const k =
				((Math.floor(p.x / 480) + 8) * 16 + Math.floor(p.z / 480) + 8) * 4 +
				species;
			const points = blocks.get(k) ?? [];
			points.push(p);
			blocks.set(k, points);
		}
	});
	const matrix = new Matrix4(),
		scale = new Vector3();
	const result: PlantBlock[] = [];
	for (const [key, points] of blocks) {
		const species = key % 4;
		const matrices = new Float32Array(32 * points.length),
			colors = new Float32Array(6 * points.length);
		const bounds = new Box3();
		points.forEach((p, index) => {
			bounds.expandByPoint(p);
			const height =
				species === 0 ? 0.25 + random() ** 2 * 0.88 : 3 + random() * 10;
			const width =
				height *
				(species === 0 ? 2.1 : species === 1 ? 0.94 : 0.62) *
				(0.8 + random() * 0.42);
			const angle = random() * Math.PI;
			const light = 0.47 + random() * 0.45;
			const r = light * (0.86 + random() * 0.27),
				g = light * (0.89 + random() * 0.19),
				b = light * (0.71 + random() * 0.28);
			for (let k = 0; k < 2; k++) {
				const i = index * 2 + k;
				matrix
					.makeRotationY(angle + (k * Math.PI) / 2)
					.scale(scale.set(width, height, 1))
					.setPosition(p)
					.toArray(matrices, i * 16);
				colors[i * 3] = r;
				colors[i * 3 + 1] = g;
				colors[i * 3 + 2] = b;
			}
		});
		const sphere = bounds.getBoundingSphere(new Sphere());
		result.push({
			species,
			matrices,
			colors,
			center: sphere.center.toArray(),
			radius: sphere.radius + (species === 0 ? 2 : 16),
		});
	}
	return result;
}

self.onmessage = ({
	data,
}: MessageEvent<{ ground: GroundMesh[]; roads: GroundMesh[] }>) => {
	const blocks = scatter(data.ground, data.roads);
	self.postMessage(blocks, {
		transfer: blocks.flatMap((b) => [b.matrices.buffer, b.colors.buffer]),
	});
};
