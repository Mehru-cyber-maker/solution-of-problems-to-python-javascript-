"use client";

import { Html, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import {
  BufferAttribute,
  Color,
  type Group,
  type InstancedMesh,
  type LineSegments,
  type Mesh,
  Vector3,
} from "three";

import { signal } from "@/design/tokens";
import type { AirLink, AirNode } from "@/lib/airspace/model";
import { recordTiming, registerRendererStats } from "@/lib/perf";

import type { AirspaceEngine } from "./engine";
import { sceneCaption } from "./labels";

/** The part of OrbitControls the page uses ("Reset view"). */
export interface ResettableControls {
  reset(): void;
}

/** Links drawn (more are ignored; the mock has 8, a real stack a few dozen at most). */
const MAX_LINKS = 128;
const SEGMENTS = 20;
const LINK_COLOUR = new Color("#4f6b93");
const FLAGGED_COLOUR = new Color(signal.malicious);
const NORMAL_SIZE = 0.06;
const MALICIOUS_SIZE = 0.13;

function Particles({ engine }: { engine: AirspaceEngine }) {
  const normal = useRef<InstancedMesh>(null);
  const bad = useRef<InstancedMesh>(null);
  const cap = engine.field.capacity;

  // Every instance matrix is a uniform scale plus a translation; the scale is written once here and only the
  // translation (elements 12–14) changes per frame.
  useEffect(() => {
    for (const mesh of [normal.current, bad.current]) {
      if (!mesh) continue;
      const a = mesh.instanceMatrix.array as Float32Array;
      for (let i = 0; i < cap; i++) {
        const o = i * 16;
        a.fill(0, o, o + 16);
        a[o] = a[o + 5] = a[o + 10] = a[o + 15] = 1;
      }
      mesh.count = 0;
      mesh.instanceMatrix.needsUpdate = true;
    }
  }, [cap]);

  useFrame(() => {
    const t0 = performance.now();
    const f = engine.field;
    const write = (mesh: InstancedMesh | null, pos: Float32Array, n: number) => {
      if (!mesh) return;
      const a = mesh.instanceMatrix.array as Float32Array;
      for (let i = 0; i < n; i++) {
        a[i * 16 + 12] = pos[i * 3] ?? 0;
        a[i * 16 + 13] = pos[i * 3 + 1] ?? 0;
        a[i * 16 + 14] = pos[i * 3 + 2] ?? 0;
      }
      mesh.count = n;
      mesh.instanceMatrix.clearUpdateRanges();
      mesh.instanceMatrix.addUpdateRange(0, Math.max(1, n) * 16);
      mesh.instanceMatrix.needsUpdate = true;
    };
    write(normal.current, f.normalPos, f.normalCount);
    write(bad.current, f.badPos, f.badCount);
    recordTiming("particle-upload", performance.now() - t0);
  });

  return (
    <>
      <instancedMesh ref={normal} args={[undefined, undefined, cap]} frustumCulled={false}>
        <icosahedronGeometry args={[NORMAL_SIZE, 1]} />
        <meshBasicMaterial color={signal.normal} toneMapped={false} />
      </instancedMesh>
      <instancedMesh ref={bad} args={[undefined, undefined, cap]} frustumCulled={false}>
        <octahedronGeometry args={[MALICIOUS_SIZE, 0]} />
        <meshBasicMaterial color={signal.malicious} toneMapped={false} />
      </instancedMesh>
    </>
  );
}

/** Pre-allocated vertex buffers for every link, rewritten from the curves each frame. */
class LinkBuffers {
  readonly pos = new Float32Array(MAX_LINKS * SEGMENTS * 2 * 3);
  readonly col = new Float32Array(MAX_LINKS * SEGMENTS * 2 * 3);
  private readonly p = new Float32Array(3);

  /** Writes all link segments; returns the vertex count. */
  update(driver: AirspaceEngine["driver"]): number {
    const n = Math.min(MAX_LINKS, driver.links.length);
    const { pos, col, p } = this;
    let v = 0;
    for (let l = 0; l < n; l++) {
      const c = driver.links[l]?.flagged ? FLAGGED_COLOUR : LINK_COLOUR;
      for (let s = 0; s < SEGMENTS; s++) {
        for (let e = 0; e < 2; e++) {
          driver.curve(l, (s + e) / SEGMENTS, p, 0);
          pos[v * 3] = p[0] ?? 0;
          pos[v * 3 + 1] = p[1] ?? 0;
          pos[v * 3 + 2] = p[2] ?? 0;
          col[v * 3] = c.r;
          col[v * 3 + 1] = c.g;
          col[v * 3 + 2] = c.b;
          v++;
        }
      }
    }
    return v;
  }
}

/** All links in one draw call. */
function Links({ engine }: { engine: AirspaceEngine }) {
  const ref = useRef<LineSegments>(null);
  const buffers = useMemo(() => new LinkBuffers(), []);

  useEffect(() => {
    const geo = ref.current?.geometry;
    if (!geo) return;
    geo.setAttribute("position", new BufferAttribute(buffers.pos, 3));
    geo.setAttribute("color", new BufferAttribute(buffers.col, 3));
  }, [buffers]);

  useFrame(() => {
    const geo = ref.current?.geometry;
    if (!geo) return;
    geo.setDrawRange(0, buffers.update(engine.driver));
    const a = geo.getAttribute("position");
    const b = geo.getAttribute("color");
    if (a) a.needsUpdate = true;
    if (b) b.needsUpdate = true;
  });

  return (
    <lineSegments ref={ref} frustumCulled={false}>
      <bufferGeometry />
      <lineBasicMaterial vertexColors transparent opacity={0.6} />
    </lineSegments>
  );
}

function NodeShape({ node, reduced }: { node: AirNode; reduced: boolean }) {
  const pulse = useRef<Mesh>(null);
  useFrame(({ clock }) => {
    if (!pulse.current) return;
    const s = node.flagged && !reduced ? 1 + 0.18 * Math.sin(clock.elapsedTime * 5) : 1;
    pulse.current.scale.setScalar(s);
  });
  if (node.role === "gcs") {
    return (
      <group>
        <mesh position={[0, 0.15, 0]}>
          <cylinderGeometry args={[0.45, 0.55, 0.3, 8]} />
          <meshStandardMaterial color="#334766" flatShading />
        </mesh>
        <mesh position={[0, 0.55, 0]} rotation={[0.5, 0, 0]}>
          <coneGeometry args={[0.32, 0.22, 12, 1, true]} />
          <meshStandardMaterial color={signal.normal} side={2} flatShading />
        </mesh>
      </group>
    );
  }
  if (node.role === "drone") {
    return (
      <group>
        <mesh>
          <boxGeometry args={[0.32, 0.08, 0.32]} />
          <meshStandardMaterial color="#c9d6ea" flatShading />
        </mesh>
        {[
          [0.26, 0.26],
          [-0.26, 0.26],
          [0.26, -0.26],
          [-0.26, -0.26],
        ].map(([x, z]) => (
          <mesh key={`${x}${z}`} position={[x ?? 0, 0.05, z ?? 0]}>
            <cylinderGeometry args={[0.13, 0.13, 0.015, 12]} />
            <meshStandardMaterial color={signal.normal} transparent opacity={0.7} />
          </mesh>
        ))}
      </group>
    );
  }
  return (
    <mesh ref={pulse}>
      <icosahedronGeometry args={[node.flagged ? 0.3 : 0.22, 0]} />
      <meshStandardMaterial
        color={node.flagged ? signal.malicious : "#6b7a93"}
        emissive={node.flagged ? signal.malicious : "#000000"}
        emissiveIntensity={node.flagged ? 0.6 : 0}
        wireframe={!node.flagged}
        flatShading
      />
    </mesh>
  );
}

function Nodes({
  engine,
  nodes,
  reduced,
}: {
  engine: AirspaceEngine;
  nodes: AirNode[];
  reduced: boolean;
}) {
  const groups = useRef(new Map<string, Group>());
  const p = useMemo(() => new Float32Array(3), []);
  useFrame(() => {
    engine.driver.nodes.forEach((n, i) => {
      const g = groups.current.get(n.key);
      if (!g) return;
      engine.driver.nodePosition(i, p);
      g.position.set(p[0] ?? 0, p[1] ?? 0, p[2] ?? 0);
    });
  });
  return (
    <>
      {nodes.map((n) => (
        <group
          key={n.key}
          ref={(g) => {
            if (g) groups.current.set(n.key, g);
            else groups.current.delete(n.key);
          }}
          position={n.pos}
        >
          <NodeShape node={n} reduced={reduced} />
          <Html
            position={[0, n.role === "gcs" ? 1 : 0.5, 0]}
            center
            zIndexRange={[10, 0]}
            style={{ pointerEvents: "none" }}
          >
            <div
              aria-hidden="true"
              className={`whitespace-nowrap rounded-full border bg-sunken/85 px-2 py-0.5 text-xs ${
                n.flagged ? "border-malicious text-malicious" : "border-line text-ink-muted"
              }`}
            >
              {n.flagged ? "⚠ " : ""}
              {sceneCaption(n)}
            </div>
          </Html>
        </group>
      ))}
    </>
  );
}

/** Reduced motion: no flowing particles; each link shows its message rate instead. */
function LinkRates({ engine, links }: { engine: AirspaceEngine; links: AirLink[] }) {
  const p = useMemo(() => new Float32Array(3), []);
  return (
    <>
      {links.map((l, i) => {
        engine.driver.curve(i, 0.5, p, 0);
        return (
          <Html
            key={l.key}
            position={[p[0] ?? 0, p[1] ?? 0, p[2] ?? 0]}
            center
            zIndexRange={[9, 0]}
          >
            <div
              aria-hidden="true"
              className={`rounded border bg-sunken/85 px-1.5 font-mono text-[11px] ${
                l.flagged ? "border-malicious text-malicious" : "border-line text-ink-muted"
              }`}
            >
              {l.flagged ? "⚠ " : ""}
              {Math.round(l.rate)}/s
            </div>
          </Html>
        );
      })}
    </>
  );
}

/** Drives the shared engine once per frame, before anything draws, and registers the projector. */
function Driver({ engine, reduced }: { engine: AirspaceEngine; reduced: boolean }) {
  const camera = useThree((s) => s.camera);
  const gl = useThree((s) => s.gl);
  const v = useMemo(() => new Vector3(), []);

  useEffect(() => {
    engine.setProjector((cls, index) => {
      const pos = cls === "malicious" ? engine.field.badPos : engine.field.normalPos;
      v.set(pos[index * 3] ?? 0, pos[index * 3 + 1] ?? 0, pos[index * 3 + 2] ?? 0).project(camera);
      if (v.z > 1) return null;
      const r = gl.domElement.getBoundingClientRect();
      return { x: r.left + ((v.x + 1) / 2) * r.width, y: r.top + ((1 - v.y) / 2) * r.height };
    });
    return () => engine.setProjector(null);
  }, [engine, camera, gl, v]);

  useEffect(
    () =>
      registerRendererStats(() => ({
        calls: gl.info.render.calls,
        triangles: gl.info.render.triangles,
        geometries: gl.info.memory.geometries,
        textures: gl.info.memory.textures,
      })),
    [gl],
  );

  useFrame((_, delta) => {
    const t0 = performance.now();
    engine.driver.tick(delta * 1000, reduced);
    if (!reduced) engine.field.step(engine.clock.now(), engine.driver.curve);
    recordTiming("particle-step", performance.now() - t0);
  }, -1);
  return null;
}

export default function AirspaceCanvas({
  engine,
  nodes,
  links,
  reduced,
  controlsRef,
  onReady,
}: {
  engine: AirspaceEngine;
  nodes: AirNode[];
  links: AirLink[];
  reduced: boolean;
  controlsRef: { current: ResettableControls | null };
  onReady: () => void;
}) {
  return (
    <Canvas
      dpr={[1, 1.75]}
      camera={{ position: [0, 7.5, 11], fov: 45 }}
      gl={{ antialias: true, powerPreference: "high-performance", alpha: true }}
      onCreated={onReady}
      aria-hidden="true"
    >
      <hemisphereLight args={["#cfeeff", "#0b1220", 1.1]} />
      <directionalLight position={[4, 8, 3]} intensity={1.8} />
      <gridHelper args={[26, 26, "#25344d", "#141f31"]} />
      <Driver engine={engine} reduced={reduced} />
      <Links engine={engine} />
      <Nodes engine={engine} nodes={nodes} reduced={reduced} />
      {reduced ? <LinkRates engine={engine} links={links} /> : <Particles engine={engine} />}
      <OrbitControls
        ref={(c) => {
          controlsRef.current = c as unknown as ResettableControls | null;
        }}
        enablePan={false}
        enableDamping={!reduced}
        minDistance={6}
        maxDistance={32}
        maxPolarAngle={Math.PI * 0.47}
      />
    </Canvas>
  );
}
