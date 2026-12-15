#!/usr/bin/env node
/** 使用 Node.js 内置接口提供预构建离线资源的静态服务。 */
import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, isAbsolute, relative, resolve } from "node:path";

const root = resolve(process.argv[2] ?? "dist");
const port = Number(process.argv[3] ?? 8080);
if (!(await stat(root).catch(() => undefined))?.isDirectory()) {
	throw new Error(`找不到构建目录 ${root}，请先执行 pnpm build。`);
}
const mime = {
	".html": "text/html; charset=utf-8",
	".js": "text/javascript; charset=utf-8",
	".css": "text/css; charset=utf-8",
	".json": "application/json; charset=utf-8",
	".png": "image/png",
	".jpg": "image/jpeg",
	".jpeg": "image/jpeg",
	".svg": "image/svg+xml",
	".webp": "image/webp",
	".wasm": "application/wasm",
	".glb": "model/gltf-binary",
	".gltf": "model/gltf+json",
	".terrain": "application/octet-stream",
	".woff": "font/woff",
	".woff2": "font/woff2",
	".otf": "font/otf",
	".ttf": "font/ttf",
};
const server = createServer(async (request, response) => {
	try {
		if (!["GET", "HEAD"].includes(request.method)) {
			response.writeHead(405, { Allow: "GET, HEAD" }).end();
			return;
		}
		const pathname = decodeURIComponent(
			new URL(request.url, "http://localhost").pathname,
		);
		let file = resolve(root, `.${pathname}`);
		const offset = relative(root, file);
		if (offset.startsWith("..") || isAbsolute(offset)) {
			response.writeHead(403).end();
			return;
		}
		let info = await stat(file).catch(() => undefined);
		if (info?.isDirectory()) {
			file = resolve(file, "index.html");
			info = await stat(file).catch(() => undefined);
		}
		if (!info?.isFile()) {
			response
				.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" })
				.end("资源不存在");
			return;
		}
		response.writeHead(200, {
			"Content-Type": mime[extname(file)] ?? "application/octet-stream",
			"Content-Length": info.size,
			"X-Content-Type-Options": "nosniff",
			"Cache-Control":
				/(?:index\.html|manifest\.json|layer\.json|tileset\.json)$/.test(file)
					? "no-cache"
					: "public, max-age=3600",
		});
		if (request.method === "HEAD") response.end();
		else
			createReadStream(file)
				.on("error", () => response.destroy())
				.pipe(response);
	} catch {
		if (!response.headersSent) response.writeHead(400);
		response.end();
	}
});
server.listen(port, "127.0.0.1", () => {
	console.log(`离线道路示例：http://127.0.0.1:${port}/?screen=road`);
});
for (const signal of ["SIGINT", "SIGTERM"]) {
	process.on(signal, () => {
		server.close();
		server.closeAllConnections();
	});
}
