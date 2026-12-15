#!/usr/bin/env node
/** 在独立目录生成并验证，避免制作中断时破坏当前大屏。 */
import { spawnSync } from "node:child_process";
import {
	copyFileSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	renameSync,
	rmSync,
} from "node:fs";
import { join, resolve } from "node:path";

const tools = import.meta.dirname;
const work = join(tools, "work");
const target = resolve(tools, "../../public/road/wulong");
const verify = join(tools, "verify-resources.mjs");
const folders = ["terrain", "imagery", "routes", "models"];

function run(command, ...args) {
	const { error, status } = spawnSync(command, args, { stdio: "inherit" });
	if (error) throw error;
	if (status !== 0) throw new Error(`道路资源生成失败 ${command} ${args[0]}`);
}

const blender = process.env.BLENDER || "blender";
const venv = join(work, "venv");
const python = join(
	venv,
	process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
);
const source = join(work, "source");
const details = join(work, "details");
const vegetation = join(work, "vegetation");
const routes = join(source, "actual-routes.json");
const grid = join(source, "terrain.npz");
mkdirSync(work, { recursive: true });
run(blender, "--version");
if (!existsSync(python)) {
	run(process.env.PYTHON || "python3", "-m", "venv", venv);
}
run(python, "-m", "pip", "install", "-r", join(tools, "requirements.txt"));

const temp = mkdtempSync(join(work, "build-"));
const output = join(temp, "wulong");
try {
	mkdirSync(output);
	for (const file of ["manifest.json", "roads.geojson"]) {
		copyFileSync(join(target, file), join(output, file));
	}
	run(
		python,
		join(tools, "prepare-terrain.py"),
		"--source-dir",
		source,
		"--output-dir",
		output,
	);
	run(
		python,
		join(tools, "prepare-actual-routes.py"),
		"--roads",
		join(output, "roads.geojson"),
		"--grid",
		grid,
		"--output",
		routes,
	);
	run(
		python,
		join(tools, "prepare-detail-assets.py"),
		"--output",
		details,
		"--vegetation-output",
		vegetation,
	);
	run(
		blender,
		"--background",
		"--factory-startup",
		"--python-exit-code",
		"1",
		"--python",
		join(tools, "generate-models.py"),
		"--",
		"--source",
		grid,
		"--output",
		output,
		"--texture",
		join(source, "satellite.png"),
		"--actual-routes",
		routes,
		"--vegetation-source",
		vegetation,
		"--detail-source",
		details,
	);
	run(python, join(tools, "verify-actual-routes.py"), "--root", output);
	run(process.execPath, verify, "--root", output);
} catch (error) {
	rmSync(temp, { recursive: true, force: true });
	throw error;
}

// 发布失败时恢复旧目录，避免留下混合版本。
try {
	for (const folder of folders) {
		const dest = join(target, folder);
		if (existsSync(dest)) renameSync(dest, join(temp, folder));
		renameSync(join(output, folder), dest);
	}
} catch (error) {
	for (const folder of folders) {
		const dest = join(target, folder);
		if (!existsSync(join(output, folder)))
			renameSync(dest, join(output, folder));
		if (existsSync(join(temp, folder))) renameSync(join(temp, folder), dest);
	}
	throw error;
}
rmSync(temp, { recursive: true, force: true });
