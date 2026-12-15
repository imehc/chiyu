import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
	advanceDistance,
	drivePose,
	driveSpeed,
	drivingRoute,
	sampleRoute,
	validateRoute,
} from "./route.ts";

const route = {
	id: "test",
	name: "弯道与隧道",
	length: 40,
	speedKph: 60,
	points: [
		{ distance: 0, x: 0, y: 0, z: 100, kind: "surface", speedKph: 60 },
		{ distance: 10, x: 0, y: 10, z: 101, kind: "surface", speedKph: 60 },
		{ distance: 20, x: 10, y: 10, z: 102, kind: "tunnel", speedKph: 30 },
		{ distance: 30, x: 10, y: 0, z: 101, kind: "tunnel", speedKph: 30 },
		{ distance: 40, x: 20, y: 0, z: 100, kind: "surface", speedKph: 60 },
	],
	prefetch: [],
};

test("authored lane is followed through turns and tunnel grades", () => {
	validateRoute(route);
	assert.deepEqual(sampleRoute(route, 15), {
		distance: 15,
		x: 5,
		y: 10,
		z: 101.5,
		kind: "tunnel",
		speedKph: 30,
	});
	assert.equal(sampleRoute(route, 25).x, 10);
	assert.equal(sampleRoute(route, 25).y, 5);
	assert.equal(sampleRoute(route, -5).distance, 0);
	assert.equal(sampleRoute(route, 100).distance, 40);
});

test("distance integration is stable across frame rates and speed zones", () => {
	function simulate(fps) {
		let distance = 0;
		for (let i = 0; i < fps * 2; i++)
			distance = advanceDistance(route, distance, 1 / fps, 1);
		return distance;
	}
	assert.ok(Math.abs(simulate(10) - simulate(60)) < 0.1);
	assert.ok(simulate(60) > 18 && simulate(60) < 28);
});

test("paused time and background-tab gaps cannot jump the vehicle", () => {
	assert.equal(advanceDistance(route, 10, 0, 1), 10);
	assert.ok(advanceDistance(route, 10, 30, 2) < 14);
	assert.equal(advanceDistance(route, 40, 0.1, 2), 40);
});

for (const [id, bend] of [
	["highway", 1462],
	["mountain", 1428],
]) {
	const file = new URL(
		`../../../../public/road/wulong/routes/${id}.json`,
		import.meta.url,
	);
	const road = JSON.parse(readFileSync(file, "utf8"));
	test(`${id}: braking finishes with visible pavement ahead and reaches the exact stop`, () => {
		const trip = drivingRoute(road);
		validateRoute(trip);
		assert.ok(road.length - trip.length >= 20);
		let d = trip.length - 20;
		for (let i = 0; i < 600 && d < trip.length; i++)
			d = advanceDistance(trip, d, 1 / 60, 1, driveSpeed);
		assert.equal(d, trip.length);
		assert.equal(driveSpeed(trip, d), 0);
	});
	test(`${id}: the camera stays within 5 cm of the lane and looks forward through the endpoint`, () => {
		validateRoute(road);
		for (const { distance } of road.points) {
			const p = sampleRoute(road, distance);
			const eye = drivePose(road, distance);
			assert.ok(
				Math.hypot(eye.x - p.x, eye.y - p.y, eye.z - p.z) < 0.05,
				`lane offset at ${distance}`,
			);
			const a = sampleRoute(road, distance - 1),
				b = sampleRoute(road, distance + 1);
			assert.ok(
				Number.isFinite(eye.dz) &&
					eye.dx * (b.x - a.x) + eye.dy * (b.y - a.y) > 0,
			);
		}
	});
	test(`${id}: the car brakes before the tight bend and accelerates out at any frame rate`, () => {
		const speed = (d) => driveSpeed(road, d);
		assert.ok(speed(bend - 10) > speed(bend - 5));
		assert.ok(speed(bend - 5) > speed(bend));
		assert.ok(speed(bend) < speed(bend + 10));
		for (let d = 1; d < road.length; d++) {
			const acceleration = (speed(d) ** 2 - speed(d - 1) ** 2) / 2;
			assert.ok(acceleration >= -2.6001 && acceleration <= 1.8001);
		}
		function simulate(fps) {
			let d = bend - 30;
			for (let i = 0; i < fps * 9; i++)
				d = advanceDistance(road, d, 1 / fps, 1, driveSpeed);
			return d;
		}
		assert.ok(simulate(60) > bend + 10);
		assert.ok(Math.abs(simulate(24) - simulate(144)) < 0.02);
	});
}

test("duplicate distances and nonfinite heights reject invalid asset trajectories", () => {
	assert.throws(() =>
		validateRoute({
			...route,
			points: route.points.map((p, i) => (i === 1 ? { ...p, distance: 0 } : p)),
		}),
	);
	assert.throws(() =>
		validateRoute({
			...route,
			points: route.points.map((p, i) =>
				i === 2 ? { ...p, z: Number.NaN } : p,
			),
		}),
	);
	assert.throws(() => validateRoute({ ...route, length: 39 }));
});
