"use client";

import { Html, useGLTF } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Suspense, useEffect, useMemo, useRef, type RefObject } from "react";
import type { Group, Object3D } from "three";

import { serviceColours } from "@/design/tokens";
import { registerRendererStats } from "@/lib/perf";

import { EXPLODE_GAP, LAYERS, poseAt } from "./layers";

const MODEL = "/models/drone.glb";

export interface StageSignal {
  /** Scroll progress through the stage, 0..1 (fixed at 1 when motion is reduced). */
  progress: number;
}

function Drone({
  signal,
  reduced,
  onReady,
}: {
  signal: RefObject<StageSignal>;
  reduced: boolean;
  onReady: () => void;
}) {
  // Meshopt-compressed and quantised; drei bundles the meshopt decoder. No Draco: nothing loads from a CDN.
  const { scene } = useGLTF(MODEL, false, true);
  const model = useMemo(() => scene.clone(true), [scene]);
  const lift = useRef<Group>(null);
  const spin = useRef<Group>(null);
  const layerNodes = useMemo(
    () =>
      LAYERS.map((l) => model.getObjectByName(l.node)).filter(
        (n): n is Object3D => n !== undefined,
      ),
    [model],
  );
  const labels = useRef<(HTMLDivElement | null)[]>([]);
  const current = useRef({ explode: reduced ? 1 : 0, turn: 0, idle: 0 });

  useEffect(() => onReady(), [onReady]);

  useFrame((_, delta) => {
    const target = poseAt(signal.current?.progress ?? 0);
    const c = current.current;
    const k = 1 - Math.exp(-delta * 6);
    c.explode += (target.explode - c.explode) * k;
    c.turn += (target.turn - c.turn) * k;
    if (!reduced) c.idle += delta * 0.25;
    layerNodes.forEach((node, i) => {
      node.position.y = c.explode * i * EXPLODE_GAP;
    });
    if (spin.current) spin.current.rotation.y = -0.6 + c.turn + c.idle;
    if (lift.current) lift.current.position.y = -c.explode * 2 * EXPLODE_GAP;
    labels.current.forEach((el) => {
      if (el) el.style.opacity = String(Math.max(0, (c.explode - 0.5) * 2));
    });
  });

  return (
    <group ref={lift}>
      <group ref={spin}>
        <primitive object={model} />
      </group>
      {/* Labels move with their layer but do not spin with the drone. */}
      {LAYERS.map((layer, i) => (
        <group key={layer.node} position={[0.95, 0, 0.45]}>
          <LayerLabel
            index={i}
            node={layerNodes[i]}
            labelRef={(el) => (labels.current[i] = el)}
            colour={serviceColours[layer.service]}
            text={layer.folder}
          />
        </group>
      ))}
    </group>
  );
}

/** A label that follows its layer node: re-parented under the node so it moves with the explosion. */
function LayerLabel({
  node,
  index,
  labelRef,
  colour,
  text,
}: {
  node: Object3D | undefined;
  index: number;
  labelRef: (el: HTMLDivElement | null) => void;
  colour: string;
  text: string;
}) {
  const anchor = useRef<Group>(null);
  useFrame(() => {
    if (anchor.current && node)
      anchor.current.position.y = node.position.y + [-0.35, -0.05, 0.08, 0.18, 0.3][index]!;
  });
  return (
    <group ref={anchor}>
      <Html center={false} zIndexRange={[10, 0]} style={{ pointerEvents: "none" }}>
        <div
          ref={labelRef}
          aria-hidden="true"
          style={{ opacity: 0, borderColor: colour }}
          className="whitespace-nowrap rounded-full border bg-sunken/80 px-2 py-0.5 font-mono text-xs text-ink"
        >
          {text}
        </div>
      </Html>
    </group>
  );
}

function Stats() {
  const gl = useThree((s) => s.gl);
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
  return null;
}

export default function DroneCanvas({
  signal,
  reduced,
  active,
  onReady,
}: {
  signal: RefObject<StageSignal>;
  reduced: boolean;
  /** False while the stage is off-screen: the render loop stops (no GPU work for an invisible canvas). */
  active: boolean;
  onReady: () => void;
}) {
  return (
    <Canvas
      dpr={[1, 1.75]}
      camera={{ position: [2.9, 1.55, 3.1], fov: 34 }}
      gl={{ antialias: true, powerPreference: "high-performance", alpha: true }}
      frameloop={active ? "always" : "never"}
      aria-hidden="true"
    >
      <hemisphereLight args={["#cfeeff", "#0b1220", 1.1]} />
      <directionalLight position={[3, 5, 2]} intensity={2.4} />
      <directionalLight position={[-3, 1.5, -2.5]} intensity={0.8} color="#a78bfa" />
      <Suspense fallback={null}>
        <Drone signal={signal} reduced={reduced} onReady={onReady} />
      </Suspense>
      <Stats />
    </Canvas>
  );
}

useGLTF.preload(MODEL, false, true);
