from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from math import cos, radians, sin, tan
from threading import Event
from typing import Callable

import numpy as np
from PIL import Image

from .opengl_viewport import MeshRenderData


@dataclass(slots=True)
class CameraSettings:
    yaw: float = -28.0
    pitch: float = 19.0
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    field_of_view: float = 42.0


@dataclass(slots=True)
class LightingSettings:
    azimuth: float = 38.0
    elevation: float = 55.0
    intensity: float = 3.0
    ambient: float = 0.18
    color: tuple[float, float, float] = (1.0, 0.94, 0.84)


@dataclass(slots=True)
class RayTraceSettings:
    width: int = 640
    height: int = 480
    samples: int = 2
    max_bounces: int = 1
    exposure: float = 1.0
    ground: bool = True
    background: tuple[float, float, float] = (0.025, 0.035, 0.05)


@dataclass(slots=True)
class _BvhNode:
    minimum: np.ndarray
    maximum: np.ndarray
    left: int = -1
    right: int = -1
    triangles: np.ndarray | None = None


class RayTracer:
    """Small packet-based CPU ray tracer used by the interactive render view."""

    def __init__(self, render_data: list[MeshRenderData]) -> None:
        vertices: list[np.ndarray] = []
        normals: list[np.ndarray] = []
        colors: list[np.ndarray] = []
        metallic: list[np.ndarray] = []
        roughness: list[np.ndarray] = []
        for mesh in render_data:
            triangles = mesh.indices.reshape(-1, 3)
            vertices.append(mesh.vertices[triangles].astype(np.float64, copy=False))
            normals.append(mesh.normals[triangles].astype(np.float64, copy=False))
            colors.append(np.tile(np.asarray(mesh.color, dtype=np.float64), (len(triangles), 1)))
            metallic.append(np.full(len(triangles), mesh.metallic, dtype=np.float64))
            roughness.append(np.full(len(triangles), mesh.roughness, dtype=np.float64))
        self.vertices = np.concatenate(vertices) if vertices else np.empty((0, 3, 3), dtype=np.float64)
        self.normals = np.concatenate(normals) if normals else np.empty((0, 3, 3), dtype=np.float64)
        self.colors = np.concatenate(colors) if colors else np.empty((0, 3), dtype=np.float64)
        self.metallic = np.concatenate(metallic) if metallic else np.empty(0, dtype=np.float64)
        self.roughness = np.concatenate(roughness) if roughness else np.empty(0, dtype=np.float64)
        self.vertex0 = self.vertices[:, 0] if len(self.vertices) else np.empty((0, 3), dtype=np.float64)
        self.edge1 = self.vertices[:, 1] - self.vertex0 if len(self.vertices) else np.empty((0, 3), dtype=np.float64)
        self.edge2 = self.vertices[:, 2] - self.vertex0 if len(self.vertices) else np.empty((0, 3), dtype=np.float64)
        if len(self.vertices):
            self.minimum = self.vertices.min(axis=(0, 1))
            self.maximum = self.vertices.max(axis=(0, 1))
        else:
            self.minimum = np.zeros(3, dtype=np.float64)
            self.maximum = np.ones(3, dtype=np.float64)
        self._nodes: list[_BvhNode] = []
        if len(self.vertices):
            self._build_bvh(np.arange(len(self.vertices), dtype=np.int32))

    def _build_bvh(self, triangle_ids: np.ndarray) -> int:
        bounds_min = self.vertices[triangle_ids].min(axis=(0, 1))
        bounds_max = self.vertices[triangle_ids].max(axis=(0, 1))
        node_index = len(self._nodes)
        self._nodes.append(_BvhNode(bounds_min, bounds_max))
        if len(triangle_ids) <= 8:
            self._nodes[node_index].triangles = triangle_ids
            return node_index
        centroids = self.vertices[triangle_ids].mean(axis=1)
        axis = int(np.argmax(np.ptp(centroids, axis=0)))
        order = triangle_ids[np.argsort(centroids[:, axis])]
        middle = len(order) // 2
        self._nodes[node_index].left = self._build_bvh(order[:middle])
        self._nodes[node_index].right = self._build_bvh(order[middle:])
        return node_index

    @staticmethod
    def _box_hits(origins: np.ndarray, directions: np.ndarray, node: _BvhNode, limit: np.ndarray) -> np.ndarray:
        safe = np.where(np.abs(directions) < 1e-12, np.copysign(1e-12, directions + 1e-30), directions)
        inverse = 1.0 / safe
        first = (node.minimum - origins) * inverse
        second = (node.maximum - origins) * inverse
        lower = np.minimum(first, second)
        upper = np.maximum(first, second)
        entry = np.maximum(np.maximum(lower[:, 0], lower[:, 1]), lower[:, 2])
        exit_ = np.minimum(np.minimum(upper[:, 0], upper[:, 1]), upper[:, 2])
        return (exit_ >= np.maximum(entry, 1e-6)) & (entry < limit)

    def _triangle_hits(
        self,
        triangle_id: int,
        origins: np.ndarray,
        directions: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Vectorized Möller–Trumbore test without allocating np.cross temporaries."""
        edge1 = self.edge1[triangle_id]
        edge2 = self.edge2[triangle_id]
        px = directions[:, 1] * edge2[2] - directions[:, 2] * edge2[1]
        py = directions[:, 2] * edge2[0] - directions[:, 0] * edge2[2]
        pz = directions[:, 0] * edge2[1] - directions[:, 1] * edge2[0]
        determinant = edge1[0] * px + edge1[1] * py + edge1[2] * pz
        valid = np.abs(determinant) > 1e-10
        inverse_det = np.divide(1.0, determinant, out=np.zeros_like(determinant), where=valid)
        t_vector = origins - self.vertex0[triangle_id]
        u = (t_vector[:, 0] * px + t_vector[:, 1] * py + t_vector[:, 2] * pz) * inverse_det
        valid &= (u >= 0.0) & (u <= 1.0)
        qx = t_vector[:, 1] * edge1[2] - t_vector[:, 2] * edge1[1]
        qy = t_vector[:, 2] * edge1[0] - t_vector[:, 0] * edge1[2]
        qz = t_vector[:, 0] * edge1[1] - t_vector[:, 1] * edge1[0]
        v = (directions[:, 0] * qx + directions[:, 1] * qy + directions[:, 2] * qz) * inverse_det
        valid &= (v >= 0.0) & ((u + v) <= 1.0)
        distance = (edge2[0] * qx + edge2[1] * qy + edge2[2] * qz) * inverse_det
        return valid, distance, u, v

    def _intersect(self, origins: np.ndarray, directions: np.ndarray, max_distance: float | np.ndarray = np.inf) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        count = len(origins)
        if np.isscalar(max_distance):
            nearest = np.full(count, float(max_distance), dtype=np.float64)
        else:
            nearest = np.asarray(max_distance, dtype=np.float64).copy()
        hit_triangle = np.full(count, -1, dtype=np.int32)
        hit_u = np.zeros(count, dtype=np.float64)
        hit_v = np.zeros(count, dtype=np.float64)
        if not self._nodes or not count:
            return nearest, hit_triangle, hit_u, hit_v
        stack: list[tuple[int, np.ndarray]] = [(0, np.arange(count, dtype=np.int32))]
        while stack:
            node_index, ray_ids = stack.pop()
            if not len(ray_ids):
                continue
            node = self._nodes[node_index]
            ray_ids = ray_ids[self._box_hits(origins[ray_ids], directions[ray_ids], node, nearest[ray_ids])]
            if not len(ray_ids):
                continue
            if node.triangles is None:
                stack.append((node.left, ray_ids))
                stack.append((node.right, ray_ids))
                continue
            ray_origins = origins[ray_ids]
            ray_directions = directions[ray_ids]
            for triangle_id in node.triangles:
                valid, distance, u, v = self._triangle_hits(triangle_id, ray_origins, ray_directions)
                local_nearest = nearest[ray_ids]
                valid &= (distance > 1e-5) & (distance < local_nearest)
                if np.any(valid):
                    selected = ray_ids[valid]
                    nearest[selected] = distance[valid]
                    hit_triangle[selected] = triangle_id
                    hit_u[selected] = u[valid]
                    hit_v[selected] = v[valid]
        return nearest, hit_triangle, hit_u, hit_v

    def _occluded(self, origins: np.ndarray, directions: np.ndarray) -> np.ndarray:
        """Return shadow-ray visibility with early exit after the first blocker."""
        count = len(origins)
        blocked = np.zeros(count, dtype=bool)
        if not self._nodes or not count:
            return blocked
        infinite_limit = np.full(count, np.inf, dtype=np.float64)
        stack: list[tuple[int, np.ndarray]] = [(0, np.arange(count, dtype=np.int32))]
        while stack:
            node_index, ray_ids = stack.pop()
            ray_ids = ray_ids[~blocked[ray_ids]]
            if not len(ray_ids):
                continue
            node = self._nodes[node_index]
            ray_ids = ray_ids[self._box_hits(origins[ray_ids], directions[ray_ids], node, infinite_limit[ray_ids])]
            if not len(ray_ids):
                continue
            if node.triangles is None:
                stack.append((node.left, ray_ids))
                stack.append((node.right, ray_ids))
                continue
            ray_origins = origins[ray_ids]
            ray_directions = directions[ray_ids]
            for triangle_id in node.triangles:
                valid, distance, _u, _v = self._triangle_hits(triangle_id, ray_origins, ray_directions)
                valid &= distance > 1e-5
                if np.any(valid):
                    blocked[ray_ids[valid]] = True
                    keep = ~valid
                    ray_ids = ray_ids[keep]
                    ray_origins = ray_origins[keep]
                    ray_directions = ray_directions[keep]
                    if not len(ray_ids):
                        break
        return blocked

    def _camera_rays(
        self,
        camera: CameraSettings,
        width: int,
        height: int,
        rows: np.ndarray,
        sample: int,
    ) -> tuple[np.ndarray, np.ndarray]:
        center = (self.minimum + self.maximum) * 0.5
        radius = max(float(np.max(self.maximum - self.minimum)) * 0.5, 1.0)
        yaw, pitch = radians(camera.yaw), radians(camera.pitch)
        orbit = np.asarray(
            (-sin(yaw) * cos(pitch), -cos(yaw) * cos(pitch), sin(pitch)),
            dtype=np.float64,
        )
        distance = radius * 2.8 / max(camera.zoom, 1e-6)
        world_up = np.asarray((0.0, 0.0, 1.0))
        forward = -orbit
        right = np.cross(forward, world_up)
        right_length = np.linalg.norm(right)
        if right_length < 1e-12:
            right = np.asarray((1.0, 0.0, 0.0))
        else:
            right /= right_length
        up = np.cross(right, forward)
        target = center - right * camera.pan_x - up * camera.pan_y
        origin = target + orbit * distance
        columns = np.arange(width, dtype=np.float64)
        grid_x, grid_y = np.meshgrid(columns, rows.astype(np.float64))
        # A deterministic low-discrepancy pattern keeps progressive passes stable.
        jitter_x = ((sample * 0.754877666) % 1.0) - 0.5 if sample else 0.0
        jitter_y = ((sample * 0.569840296) % 1.0) - 0.5 if sample else 0.0
        aspect = width / max(height, 1)
        half_height = tan(radians(camera.field_of_view) * 0.5)
        screen_x = ((grid_x + 0.5 + jitter_x) / width * 2.0 - 1.0) * aspect * half_height
        screen_y = (1.0 - (grid_y + 0.5 + jitter_y) / height * 2.0) * half_height
        directions = forward + screen_x[..., None] * right + screen_y[..., None] * up
        directions /= np.linalg.norm(directions, axis=2, keepdims=True)
        flat_directions = directions.reshape(-1, 3)
        origins = np.broadcast_to(origin, flat_directions.shape).copy()
        return origins, flat_directions

    @staticmethod
    def _sky(directions: np.ndarray, background: tuple[float, float, float]) -> np.ndarray:
        horizon = np.asarray(background, dtype=np.float64)
        zenith = np.asarray((0.12, 0.19, 0.30), dtype=np.float64)
        blend = np.clip(directions[:, 2] * 0.5 + 0.5, 0.0, 1.0)[:, None]
        return horizon * (1.0 - blend) + zenith * blend

    def _trace_radiance(
        self,
        origins: np.ndarray,
        directions: np.ndarray,
        lighting: LightingSettings,
        settings: RayTraceSettings,
        allow_reflection: bool,
    ) -> np.ndarray:
        distance, triangle, u, v = self._intersect(origins, directions)
        plane_hit = np.zeros(len(origins), dtype=bool)
        if settings.ground:
            radius = max(float(np.max(self.maximum - self.minimum)) * 0.5, 1.0)
            ground_z = float(self.minimum[2] - radius * 0.06)
            denominator = directions[:, 2]
            plane_distance = np.divide(
                ground_z - origins[:, 2],
                denominator,
                out=np.full(len(origins), np.inf),
                where=np.abs(denominator) > 1e-10,
            )
            plane_hit = (plane_distance > 1e-5) & (plane_distance < distance)
            distance[plane_hit] = plane_distance[plane_hit]
            triangle[plane_hit] = -2
        result = self._sky(directions, settings.background)
        hit = triangle != -1
        if not np.any(hit):
            return result
        ids = np.flatnonzero(hit)
        points = origins[ids] + directions[ids] * distance[ids, None]
        hit_triangles = triangle[ids]
        model = hit_triangles >= 0
        normal = np.zeros((len(ids), 3), dtype=np.float64)
        base_color = np.empty((len(ids), 3), dtype=np.float64)
        metallic = np.zeros(len(ids), dtype=np.float64)
        roughness = np.full(len(ids), 0.82, dtype=np.float64)
        if np.any(model):
            model_ids = ids[model]
            tri_ids = hit_triangles[model]
            barycentric = np.stack((1.0 - u[model_ids] - v[model_ids], u[model_ids], v[model_ids]), axis=1)
            normal[model] = np.einsum("ij,ijk->ik", barycentric, self.normals[tri_ids])
            normal[model] /= np.maximum(np.linalg.norm(normal[model], axis=1, keepdims=True), 1e-12)
            base_color[model] = self.colors[tri_ids]
            metallic[model] = self.metallic[tri_ids]
            roughness[model] = self.roughness[tri_ids]
        if np.any(~model):
            normal[~model] = (0.0, 0.0, 1.0)
            check_scale = max(float(np.max(self.maximum - self.minimum)) / 10.0, 1e-3)
            cells = np.floor(points[~model][:, (0, 1)] / check_scale).astype(np.int64)
            checker = (cells[:, 0] + cells[:, 1]) & 1
            base_color[~model] = np.where(checker[:, None] == 0, (0.18, 0.20, 0.22), (0.095, 0.11, 0.125))
        # Keep normals facing the incoming ray for two-sided imported geometry.
        facing = np.einsum("ij,ij->i", normal, directions[ids]) > 0.0
        normal[facing] *= -1.0
        azimuth, elevation = radians(lighting.azimuth), radians(lighting.elevation)
        light_direction = np.asarray(
            (cos(elevation) * cos(azimuth), cos(elevation) * sin(azimuth), sin(elevation)),
            dtype=np.float64,
        )
        light_direction = np.broadcast_to(light_direction, normal.shape)
        n_dot_l = np.clip(np.einsum("ij,ij->i", normal, light_direction), 0.0, 1.0)
        shadow_origins = points + normal * 2e-4
        visibility = (~self._occluded(shadow_origins, light_direction)).astype(np.float64)
        view = -directions[ids]
        halfway = view + light_direction
        halfway /= np.maximum(np.linalg.norm(halfway, axis=1, keepdims=True), 1e-12)
        shininess = 2.0 + (1.0 - roughness) * 126.0
        specular = np.power(np.clip(np.einsum("ij,ij->i", normal, halfway), 0.0, 1.0), shininess)
        fresnel = 0.04 * (1.0 - metallic) + metallic
        light_color = np.asarray(lighting.color, dtype=np.float64)
        diffuse = base_color * (lighting.ambient + lighting.intensity * n_dot_l[:, None] * visibility[:, None] * light_color)
        surface = diffuse + lighting.intensity * specular[:, None] * visibility[:, None] * fresnel[:, None] * light_color
        if allow_reflection and settings.max_bounces > 0 and np.any(model):
            reflect_weight = np.clip(0.04 + metallic * 0.68 + (1.0 - roughness) * 0.12, 0.0, 0.82)
            reflective = model & (reflect_weight >= 0.08)
            if np.any(reflective):
                reflection_direction = (
                    directions[ids[reflective]]
                    - 2.0
                    * np.einsum("ij,ij->i", directions[ids[reflective]], normal[reflective])[:, None]
                    * normal[reflective]
                )
                reflected = self._trace_radiance(
                    points[reflective] + normal[reflective] * 2e-4,
                    reflection_direction,
                    lighting,
                    RayTraceSettings(
                        width=settings.width,
                        height=settings.height,
                        samples=1,
                        max_bounces=0,
                        exposure=settings.exposure,
                        ground=settings.ground,
                        background=settings.background,
                    ),
                    False,
                )
                weights = reflect_weight[reflective, None]
                surface[reflective] = surface[reflective] * (1.0 - weights) + reflected * weights
        result[ids] = surface
        return result

    def render(
        self,
        camera: CameraSettings,
        lighting: LightingSettings,
        settings: RayTraceSettings,
        cancel: Event | None = None,
        progress: Callable[[Image.Image, float], None] | None = None,
    ) -> Image.Image:
        width, height = max(32, settings.width), max(32, settings.height)
        samples = max(1, settings.samples)
        accumulation = np.zeros((height, width, 3), dtype=np.float64)
        row_sample_counts = np.zeros(height, dtype=np.int16)
        rows_per_strip = 128
        strip_starts = list(range(0, height, rows_per_strip))
        completed, total = 0, samples * len(strip_starts)

        def trace_strip(sample: int, first_row: int) -> tuple[int, int, np.ndarray] | None:
            if cancel is not None and cancel.is_set():
                return None
            rows = np.arange(first_row, min(first_row + rows_per_strip, height), dtype=np.int32)
            origins, directions = self._camera_rays(camera, width, height, rows, sample)
            radiance = self._trace_radiance(origins, directions, lighting, settings, True)
            return first_row, len(rows), radiance.reshape(len(rows), width, 3)

        for sample in range(samples):
            worker_count = min(2, len(strip_starts))
            with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="ray-strip") as executor:
                futures = [executor.submit(trace_strip, sample, first_row) for first_row in strip_starts]
                for future in as_completed(futures):
                    traced = future.result()
                    if traced is None:
                        continue
                    first_row, row_count, strip = traced
                    accumulation[first_row : first_row + row_count] += strip
                    row_sample_counts[first_row : first_row + row_count] += 1
                    completed += 1
                    if progress is not None:
                        divisor = np.maximum(row_sample_counts, 1)[:, None, None]
                        progress(self._to_image(accumulation / divisor, settings.exposure), completed / total)
                    if cancel is not None and cancel.is_set():
                        for pending in futures:
                            pending.cancel()
                        break
            if cancel is not None and cancel.is_set():
                divisor = np.maximum(row_sample_counts, 1)[:, None, None]
                return self._to_image(accumulation / divisor, settings.exposure)
        return self._to_image(accumulation / samples, settings.exposure)

    @staticmethod
    def _to_image(linear: np.ndarray, exposure: float) -> Image.Image:
        mapped = 1.0 - np.exp(-np.maximum(linear, 0.0) * max(exposure, 0.01))
        srgb = np.power(np.clip(mapped, 0.0, 1.0), 1.0 / 2.2)
        return Image.fromarray(np.asarray(srgb * 255.0, dtype=np.uint8), "RGB")
