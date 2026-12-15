#!/usr/bin/env node
/** 使用 Node.js 内置接口检查完整离线资源包。 */
import {
	existsSync,
	readdirSync,
	readFileSync,
	realpathSync,
	statSync,
} from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const repository = fileURLToPath(new URL("../../", import.meta.url));
let root = path.join(repository, "public/road/wulong");
let dist = path.join(repository, "dist");
for (let index = 2; index < process.argv.length; index++) {
	const argument = process.argv[index];
	if (argument === "--root" || argument === "--dist") {
		const value = process.argv[++index];
		if (!value) throw new Error(`${argument} requires a directory`);
		if (argument === "--root") root = path.resolve(value);
		else dist = path.resolve(value);
	} else if (argument === "--help") {
		console.log(
			"node tools/road-assets/verify-resources.mjs [--root REGION] [--dist DIST]",
		);
		process.exit(0);
	} else {
		throw new Error(`Unknown argument: ${argument}`);
	}
}

const visitedTilesets = new Set();
const checkedGlbs = new Set();
const referencedFiles = new Set();
const modelTextures = new Set();
const terrainLayers = new Map();
let rootReal;

function check(condition, message) {
	if (!condition) throw new Error(message);
}

function readJson(file) {
	check(existsSync(file) && statSync(file).isFile(), `Missing JSON: ${file}`);
	referencedFiles.add(file);
	return JSON.parse(readFileSync(file, "utf8"));
}

function localUri(uri, referringFile, allowData = false) {
	check(
		typeof uri === "string" && uri.length > 0,
		`Empty URI in ${referringFile}`,
	);
	if (allowData && uri.startsWith("data:")) return null;
	check(
		!/^[a-z][a-z\d+.-]*:/i.test(uri) && !uri.startsWith("//"),
		`External URI is forbidden: ${uri} in ${referringFile}`,
	);
	const resolved = fileURLToPath(new URL(uri, pathToFileURL(referringFile)));
	check(
		resolved === root || resolved.startsWith(root + path.sep),
		`URI escapes the region package: ${uri} in ${referringFile}`,
	);
	check(existsSync(resolved), `Missing resource: ${uri} in ${referringFile}`);
	const real = realpathSync(resolved);
	check(
		real === rootReal || real.startsWith(rootReal + path.sep),
		`Resource symlink escapes the region package: ${uri}`,
	);
	if (statSync(resolved).isFile()) referencedFiles.add(resolved);
	return resolved;
}

function validateGlb(file) {
	if (checkedGlbs.has(file)) return;
	checkedGlbs.add(file);
	const buffer = readFileSync(file);
	check(
		buffer.length >= 20 && buffer.readUInt32LE(0) === 0x46546c67,
		`Invalid GLB header: ${file}`,
	);
	check(
		buffer.readUInt32LE(4) === 2 && buffer.readUInt32LE(8) === buffer.length,
		`Invalid GLB version or byte length: ${file}`,
	);
	let cursor = 12;
	let document;
	let binaryLength = 0;
	while (cursor < buffer.length) {
		check(cursor + 8 <= buffer.length, `Truncated GLB chunk header: ${file}`);
		const length = buffer.readUInt32LE(cursor);
		const type = buffer.readUInt32LE(cursor + 4);
		cursor += 8;
		check(
			length % 4 === 0 && cursor + length <= buffer.length,
			`Truncated or unaligned GLB chunk: ${file}`,
		);
		if (type === 0x4e4f534a) {
			check(
				!document && cursor === 20,
				`GLB JSON must be the first chunk: ${file}`,
			);
			document = JSON.parse(
				buffer.toString("utf8", cursor, cursor + length).replace(/\0+$/, ""),
			);
		} else if (type === 0x004e4942) {
			binaryLength += length;
		}
		cursor += length;
	}
	check(document?.asset?.version === "2.0", `Missing glTF 2.0 JSON: ${file}`);
	const bufferLengths = (document.buffers ?? []).map((resource) => {
		if (resource.uri) {
			const target = localUri(resource.uri, file, true);
			if (target) {
				check(
					statSync(target).isFile(),
					`External GLB buffer is not a file: ${target}`,
				);
				check(
					statSync(target).size >= resource.byteLength,
					`External buffer is truncated: ${target}`,
				);
			}
		} else {
			check(
				binaryLength >= resource.byteLength,
				`Embedded GLB buffer is truncated: ${file}`,
			);
		}
		return resource.byteLength;
	});
	for (const view of document.bufferViews ?? []) {
		const offset = view.byteOffset ?? 0;
		check(
			Number.isInteger(offset) &&
				offset >= 0 &&
				Number.isInteger(view.byteLength) &&
				view.byteLength > 0 &&
				offset + view.byteLength <= bufferLengths[view.buffer],
			`Invalid GLB buffer view: ${file}`,
		);
	}
	for (const resource of document.images ?? []) {
		if (resource.uri) {
			const target = localUri(resource.uri, file, true);
			if (target) {
				modelTextures.add(target);
				check(
					statSync(target).isFile(),
					`External GLB image is not a file: ${target}`,
				);
			}
		}
	}
	// 树干和叶片必须使用相同的实例变换，材质拆分不能拆散完整植被。
	const plants = { bark: [], twig: [] };
	for (const node of document.nodes ?? []) {
		const instances = node.extensions?.EXT_mesh_gpu_instancing?.attributes;
		if (!instances || node.mesh === undefined) continue;
		const transforms = Object.entries(instances).map(([attribute, index]) => {
			const accessor = document.accessors?.[index];
			const view = document.bufferViews?.[accessor?.bufferView];
			const components = attribute === "ROTATION" ? 4 : 3;
			check(
				accessor?.type === `VEC${components}` &&
					accessor.componentType === 5126 &&
					accessor.count > 0 &&
					(view?.byteOffset ?? 0) % 4 === 0 &&
					(accessor.byteOffset ?? 0) + accessor.count * components * 4 <=
						view?.byteLength,
				`Invalid ${attribute} instance accessor: ${file}`,
			);
			return accessor.count;
		});
		check(
			transforms.length > 0 &&
				transforms.every((count) => count === transforms[0]),
			`Instance attribute counts differ: ${file}`,
		);
		for (const primitive of document.meshes[node.mesh].primitives) {
			const material = document.materials?.[primitive.material]?.name;
			const part =
				material === "pine_sapling_small_bark" ||
				material === "fir_sapling_medium_branches"
					? "bark"
					: material === "pine_sapling_small_twig" ||
							material === "fir_sapling_medium_twigs"
						? "twig"
						: null;
			if (part) plants[part].push(JSON.stringify(instances));
		}
	}
	check(
		JSON.stringify(plants.bark.sort()) === JSON.stringify(plants.twig.sort()),
		`Tree bark and foliage have mismatched instance transforms: ${file}`,
	);
}

function validateTileset(file) {
	if (visitedTilesets.has(file)) return;
	visitedTilesets.add(file);
	const tileset = readJson(file);
	check(tileset.asset && tileset.root, `Missing tileset asset/root: ${file}`);
	const visit = (tile) => {
		for (const content of tile.contents ??
			(tile.content ? [tile.content] : [])) {
			const target = localUri(content.uri ?? content.url, file);
			check(statSync(target).isFile(), `Tile content is not a file: ${target}`);
			if (path.extname(target).toLowerCase() === ".json")
				validateTileset(target);
			else if (path.extname(target).toLowerCase() === ".glb")
				validateGlb(target);
			else throw new Error(`Unsupported offline tile content: ${target}`);
		}
		for (const child of tile.children ?? []) visit(child);
	};
	visit(tileset.root);
}

function validateTerrain(file) {
	const buffer = readFileSync(file);
	check(
		!(buffer[0] === 0x1f && buffer[1] === 0x8b),
		`Terrain is gzip encoded without portable HTTP headers: ${file}`,
	);
	check(
		buffer.length >= 92,
		`Terrain header is shorter than 88 bytes: ${file}`,
	);
	for (const offset of [0, 8, 16, 32, 40, 48, 56, 64, 72, 80]) {
		check(
			Number.isFinite(buffer.readDoubleLE(offset)),
			`Non-finite terrain header: ${file}`,
		);
	}
	const minimum = buffer.readFloatLE(24);
	const maximum = buffer.readFloatLE(28);
	check(
		Number.isFinite(minimum) && Number.isFinite(maximum) && minimum <= maximum,
		`Invalid terrain height range: ${file}`,
	);
	check(
		buffer.readDoubleLE(56) >= 0,
		`Negative terrain bounding sphere: ${file}`,
	);
	const vertexCount = buffer.readUInt32LE(88);
	check(
		vertexCount >= 3 && 92 + vertexCount * 6 <= buffer.length,
		`Invalid terrain vertexCount: ${file}`,
	);
	let cursor = 92;
	for (let component = 0; component < 3; component++) {
		let value = 0;
		for (let index = 0; index < vertexCount; index++) {
			const encoded = buffer.readUInt16LE(cursor);
			cursor += 2;
			value += (encoded >>> 1) ^ -(encoded & 1);
			check(
				value >= 0 && value <= 32767,
				`Invalid quantized terrain vertex: ${file}`,
			);
		}
	}
	const indexBytes = vertexCount > 65536 ? 4 : 2;
	cursor = Math.ceil(cursor / indexBytes) * indexBytes;
	check(cursor + 4 <= buffer.length, `Missing terrain triangleCount: ${file}`);
	const triangles = buffer.readUInt32LE(cursor);
	cursor += 4;
	check(
		triangles > 0 && cursor + triangles * 3 * indexBytes <= buffer.length,
		`Terrain triangle indices are truncated: ${file}`,
	);
	const readIndex = () => {
		const value =
			indexBytes === 2
				? buffer.readUInt16LE(cursor)
				: buffer.readUInt32LE(cursor);
		cursor += indexBytes;
		return value;
	};
	let highWaterMark = 0;
	for (let index = 0; index < triangles * 3; index++) {
		const code = readIndex();
		const decoded = highWaterMark - code;
		check(
			decoded >= 0 && decoded < vertexCount,
			`Terrain triangle index is out of range: ${file}`,
		);
		if (code === 0) highWaterMark++;
	}
	for (const edge of ["west", "south", "east", "north"]) {
		check(
			cursor + 4 <= buffer.length,
			`Missing ${edge} terrain edge count: ${file}`,
		);
		const count = buffer.readUInt32LE(cursor);
		cursor += 4;
		check(
			count <= vertexCount && cursor + count * indexBytes <= buffer.length,
			`Invalid ${edge} terrain edge count: ${file}`,
		);
		for (let index = 0; index < count; index++) {
			check(
				readIndex() < vertexCount,
				`Terrain ${edge} edge index is out of range: ${file}`,
			);
		}
	}
	while (cursor < buffer.length) {
		check(
			cursor + 5 <= buffer.length,
			`Truncated terrain extension header: ${file}`,
		);
		const id = buffer.readUInt8(cursor);
		const length = buffer.readUInt32LE(cursor + 1);
		cursor += 5;
		check(
			cursor + length <= buffer.length,
			`Truncated terrain extension: ${file}`,
		);
		if (id === 1)
			check(
				length === vertexCount * 2,
				`Invalid terrain normal extension: ${file}`,
			);
		cursor += length;
	}
	check(cursor === buffer.length, `Terrain byte counts do not match: ${file}`);
}

function validateTerrainLayer(directory) {
	const file = path.join(directory, "layer.json");
	const layer = readJson(file);
	check(
		layer.format === "quantized-mesh-1.0",
		`Expected quantized-mesh-1.0: ${file}`,
	);
	const available = layer.available ?? layer.availability;
	check(
		Array.isArray(available) && available.length > 0,
		`Offline terrain must declare tile availability: ${file}`,
	);
	check(
		Array.isArray(layer.tiles) && layer.tiles.length > 0,
		`Missing terrain tile template: ${file}`,
	);
	let count = 0;
	for (let level = 0; level < available.length; level++) {
		for (const range of available[level] ?? []) {
			check(
				[range.startX, range.startY, range.endX, range.endY].every(
					Number.isInteger,
				) &&
					range.startX >= 0 &&
					range.startY >= 0 &&
					range.endX >= range.startX &&
					range.endY >= range.startY,
				`Invalid terrain availability at level ${level}`,
			);
			for (let x = range.startX; x <= range.endX; x++) {
				for (let y = range.startY; y <= range.endY; y++) {
					const uri = layer.tiles[0]
						.replaceAll("{z}", String(level))
						.replaceAll("{x}", String(x))
						.replaceAll("{y}", String(y))
						.replaceAll("{version}", String(layer.version ?? "1.0.0"));
					const target = localUri(uri, file);
					validateTerrain(target);
					terrainLayers.set(
						level,
						(terrainLayers.get(level) ?? 0) + statSync(target).size,
					);
					count++;
				}
			}
		}
	}
	return count;
}

function tileX(longitude, level) {
	return ((longitude + 180) / 360) * 2 ** level;
}

function tileY(latitude, level) {
	const radians = (latitude * Math.PI) / 180;
	return (
		((1 - Math.log(Math.tan(radians) + 1 / Math.cos(radians)) / Math.PI) / 2) *
		2 ** level
	);
}

function validateImagery(imagery, manifestFile) {
	check(
		Array.isArray(imagery.bounds) &&
			imagery.bounds.length === 4 &&
			imagery.bounds.every(Number.isFinite),
		"Imagery needs finite west/south/east/north bounds",
	);
	const [west, south, east, north] = imagery.bounds;
	check(
		west >= -180 &&
			east <= 180 &&
			west < east &&
			south < north &&
			south >= -85.051129 &&
			north <= 85.051129,
		"Imagery bounds are outside the supported XYZ rectangle",
	);
	check(
		Number.isInteger(imagery.minLevel) &&
			Number.isInteger(imagery.maxLevel) &&
			imagery.minLevel >= 0 &&
			imagery.maxLevel >= imagery.minLevel &&
			imagery.maxLevel <= 24,
		"Invalid imagery min/max levels",
	);
	let count = 0;
	const layers = new Map();
	for (let level = imagery.minLevel; level <= imagery.maxLevel; level++) {
		const startX = Math.floor(tileX(west, level));
		const endX = Math.ceil(tileX(east, level)) - 1;
		const startY = Math.floor(tileY(north, level));
		const endY = Math.ceil(tileY(south, level)) - 1;
		for (let x = startX; x <= endX; x++) {
			for (let y = startY; y <= endY; y++) {
				const uri = imagery.url
					.replaceAll("{z}", String(level))
					.replaceAll("{x}", String(x))
					.replaceAll("{y}", String(y));
				const target = localUri(uri, manifestFile);
				const buffer = readFileSync(target);
				check(
					buffer.length >= 24 &&
						buffer
							.subarray(0, 8)
							.equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])),
					`Invalid XYZ PNG: ${target}`,
				);
				check(
					buffer.readUInt32BE(16) > 0 && buffer.readUInt32BE(20) > 0,
					`Empty XYZ PNG: ${target}`,
				);
				layers.set(level, (layers.get(level) ?? 0) + buffer.length);
				count++;
			}
		}
	}
	return { count, layers };
}

function walk(directory) {
	if (!existsSync(directory)) return [];
	return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
		const target = path.join(directory, entry.name);
		return entry.isDirectory()
			? walk(target)
			: [{ path: target, bytes: statSync(target).size }];
	});
}

function layerReport(layers) {
	return Object.fromEntries([...layers].sort((a, b) => a[0] - b[0]));
}

try {
	check(existsSync(root), `Region package is missing: ${root}`);
	rootReal = realpathSync(root);
	const manifestFile = path.join(root, "manifest.json");
	const manifest = readJson(manifestFile);
	check(
		manifest.version === 1 && typeof manifest.name === "string",
		"Invalid road manifest version/name",
	);
	check(
		Array.isArray(manifest.origin) &&
			manifest.origin.length === 3 &&
			manifest.origin.every(Number.isFinite),
		"Invalid region origin",
	);
	const terrainDirectory = localUri(manifest.terrain?.url, manifestFile);
	check(
		statSync(terrainDirectory).isDirectory(),
		"Terrain URL must name a directory",
	);
	const terrainCount = validateTerrainLayer(terrainDirectory);
	const imagery = validateImagery(manifest.imagery, manifestFile);
	validateTileset(localUri(manifest.models?.url, manifestFile));
	if (manifest.surfaceModels)
		validateTileset(localUri(manifest.surfaceModels.url, manifestFile));
	if (manifest.vegetationModels)
		validateTileset(localUri(manifest.vegetationModels.url, manifestFile));
	if (manifest.onlineImagery) {
		check(
			new URL(manifest.onlineImagery.url).protocol === "https:",
			"Online imagery must use HTTPS",
		);
		check(
			Number.isInteger(manifest.onlineImagery.maxLevel),
			"Invalid online imagery level",
		);
	}
	check(
		Array.isArray(manifest.routes) && manifest.routes.length > 0,
		"Manifest has no routes",
	);
	for (const uri of manifest.routes) {
		const route = readJson(localUri(uri, manifestFile));
		check(
			typeof route.id === "string" &&
				route.points?.length >= 2 &&
				Number.isFinite(route.length) &&
				route.length > 0,
			`Invalid route: ${uri}`,
		);
		for (const prefetch of route.prefetch ?? []) {
			for (const contentUri of prefetch.uris ?? []) {
				// 预取地址相对区域根目录解析，与场景加载保持一致。
				localUri(contentUri, manifestFile);
			}
		}
	}
	const files = walk(root);
	const categories = {};
	const modelLayers = new Map();
	for (const file of files) {
		const relative = path.relative(root, file.path);
		const category = relative.includes(path.sep)
			? relative.split(path.sep)[0]
			: "manifestAndSources";
		categories[category] = (categories[category] ?? 0) + file.bytes;
		const level = /^models[\\/]tiles[\\/](\d+)-/.exec(relative)?.[1];
		if (level !== undefined)
			modelLayers.set(
				Number(level),
				(modelLayers.get(Number(level)) ?? 0) + file.bytes,
			);
		if (path.extname(file.path) === ".glb") validateGlb(file.path);
	}
	for (const file of files) {
		if (path.dirname(file.path) === path.join(root, "models/textures")) {
			check(
				modelTextures.has(file.path),
				`Unused model texture: ${path.relative(root, file.path)}`,
			);
		}
	}
	const roadBytes = files.reduce((sum, file) => sum + file.bytes, 0);
	const cesiumDirectory = path.join(dist, "cesium");
	const cesiumFiles = walk(cesiumDirectory);
	const cesiumBytes = cesiumFiles.reduce((sum, file) => sum + file.bytes, 0);
	const distFiles = walk(dist);
	console.log(
		JSON.stringify(
			{
				status: "passed",
				region: manifest.name,
				files: files.length,
				referencedFiles: referencedFiles.size,
				terrainTiles: terrainCount,
				imageryTiles: imagery.count,
				glbModels: checkedGlbs.size,
				tilesets: visitedTilesets.size,
				bytesByCategory: categories,
				terrainBytesByLevel: layerReport(terrainLayers),
				imageryBytesByLevel: layerReport(imagery.layers),
				modelBytesByLevel: layerReport(modelLayers),
				roadDataBytes: roadBytes,
				fullDistBytes: distFiles.length
					? distFiles.reduce((sum, file) => sum + file.bytes, 0)
					: null,
				cesiumStaticBytes: cesiumFiles.length ? cesiumBytes : null,
				staticPackageIncrementBytes: cesiumFiles.length
					? roadBytes + cesiumBytes
					: null,
				incrementNote:
					"Road assets plus copied Cesium static files; application JS/CSS is excluded.",
			},
			null,
			2,
		),
	);
} catch (error) {
	console.error(`Offline resource validation failed: ${error.message}`);
	process.exitCode = 1;
}
