"use client";

import { Html, Line, OrbitControls, useGLTF } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import gsap from "gsap";
import { Suspense, useEffect, useMemo, useRef } from "react";
import {
  Color,
  Mesh,
  MeshStandardMaterial,
  Vector3,
  type Group,
  type Object3D,
  type PerspectiveCamera,
} from "three";

import { signal } from "@/design/tokens";
import { COMPONENTS, type ComponentRisk } from "@/lib/anatomy/model";
import {
  DIMMED_OPACITY,
  OVERVIEW,
  SHELL_OPACITY,
  explodedPosition,
  flowPoints,
  zoomLevelFor,
  type CameraPreset,
  type Vec3,
  type ZoomLevel,
} from "@/lib/anatomy/scene";
import { registerRendererStats } from "@/lib/perf";

const MODEL = "/models/anatomy.glb";

/** The part of OrbitControls the camera rig uses. */
interface Controls {
  target: Vector3;
  update: () => void;
}
const RED = new Color(signal.malicious);
const CYAN = new Color(signal.normal);
const BLACK = new Color(0, 0, 0);

export interface CameraRequest {
  preset: CameraPreset;
  /** Changes for every request, so asking for the same preset twice still moves the camera. */
  key: string;
}

export interface AnatomyCanvasProps {
  risk: Record<string, ComponentRisk>;
  selected: string | null;
  level: ZoomLevel;
  explode: number;
  reduced: boolean;
  camera: CameraRequest;
  onSelect: (id: string) => void;
  onZoomLevel: (level: 0 | 1) => void;
  onReady: () => void;
}

interface Part {
  id: string;
  node: Object3D;
  base: Vec3;
  materials: MeshStandardMaterial[];
}

/** Clones every material under `node` so parts can fade and glow independently. */
function ownMaterials(node: Object3D): MeshStandardMaterial[] {
  const out: MeshStandardMaterial[] = [];
  node.traverse((o) => {
    if (o instanceof Mesh && o.material instanceof MeshStandardMaterial) {
      const m = o.material.clone();
      m.transparent = true;
      o.material = m;
      out.push(m);
    }
  });
  return out;
}

function Drone(props: AnatomyCanvasProps) {
  const { scene } = useGLTF(MODEL, false, true);
  const model = useMemo(() => scene.clone(true), [scene]);
  const { shell, parts } = useMemo(() => {
    const shellNode = model.getObjectByName("shell");
    const list: Part[] = COMPONENTS.flatMap((c) => {
      const node = model.getObjectByName(c.mesh_node);
      if (!node) return [];
      return [
        { id: c.id, node, base: c.camera.target as unknown as Vec3, materials: ownMaterials(node) },
      ];
    });
    return { shell: shellNode ? ownMaterials(shellNode) : [], parts: list };
  }, [model]);

  const state = useRef({ shell: 1, t: 0 });
  const pins = useRef<Record<string, Group | null>>({});
  const { onReady } = props;
  useEffect(() => onReady(), [onReady]);

  useFrame((_, delta) => {
    const s = state.current;
    s.t += delta;
    // L1 transition well under 400 ms (§9); reduced motion: instant.
    const k = props.reduced ? 1 : 1 - Math.exp(-delta * 14);
    s.shell += (SHELL_OPACITY[props.level] - s.shell) * k;
    const shellOpacity = s.shell;
    shell.forEach((m) => {
      m.opacity = shellOpacity;
      m.depthWrite = shellOpacity > 0.98;
    });
    const pulse = props.reduced ? 0.55 : 0.4 + 0.3 * Math.sin(s.t * 4);
    parts.forEach((p) => {
      const target = explodedPosition(p.base, props.explode);
      const pos = p.node.position;
      pos.set(
        pos.x + (target[0] - pos.x) * k,
        pos.y + (target[1] - pos.y) * k,
        pos.z + (target[2] - pos.z) * k,
      );
      pins.current[p.id]?.position.copy(pos);

      const dimmed = props.level === 2 && props.selected !== null && props.selected !== p.id;
      const opacity = dimmed ? DIMMED_OPACITY : 1;
      const level = props.risk[p.id]?.level ?? "none";
      const strength = level === "high" ? pulse : level === "medium" ? pulse * 0.7 : pulse * 0.45;
      const glow =
        level !== "none"
          ? RED.clone().multiplyScalar(strength)
          : props.selected === p.id
            ? CYAN.clone().multiplyScalar(0.3)
            : BLACK;
      p.materials.forEach((m) => {
        m.opacity += (opacity - m.opacity) * k;
        m.depthWrite = m.opacity > 0.98;
        m.emissive.copy(glow);
      });
    });
  });

  const flow = useMemo(() => flowPoints(props.explode), [props.explode]);

  return (
    <group>
      <primitive object={model} />
      {props.level > 0 ? <FlowLine points={flow} reduced={props.reduced} /> : null}
      {COMPONENTS.map((c) => (
        <group key={c.id} ref={(g) => void (pins.current[c.id] = g)}>
          <Pin
            name={c.name}
            risk={props.risk[c.id]}
            selected={props.selected === c.id}
            labelled={props.level > 0}
            onSelect={() => props.onSelect(c.id)}
          />
        </group>
      ))}
    </group>
  );
}

/** A hotspot pin. The list under the scene is the keyboard and screen-reader path, so pins stay out of both. */
function Pin({
  name,
  risk,
  selected,
  labelled,
  onSelect,
}: {
  name: string;
  risk: ComponentRisk | undefined;
  selected: boolean;
  labelled: boolean;
  onSelect: () => void;
}) {
  const hot = risk !== undefined && risk.level !== "none";
  return (
    <Html center zIndexRange={[20, 0]}>
      <button
        type="button"
        tabIndex={-1}
        aria-hidden="true"
        onClick={onSelect}
        className={`flex items-center gap-1 whitespace-nowrap rounded-full border px-1.5 py-0.5 text-[11px] backdrop-blur ${
          hot
            ? "anatomy-pin-hot border-malicious/70 bg-malicious/20 text-ink"
            : selected
              ? "border-normal bg-normal/25 text-ink"
              : "border-line bg-sunken/70 text-ink-muted"
        }`}
      >
        {hot ? (
          <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
            <path d="M6 1.2l5 9H1z" className="fill-malicious" />
          </svg>
        ) : (
          <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
            <circle cx="5" cy="5" r="3.5" className="fill-normal" />
          </svg>
        )}
        {labelled || selected ? <span>{name}</span> : null}
      </button>
    </Html>
  );
}

function FlowLine({ points, reduced }: { points: Vec3[]; reduced: boolean }) {
  const ref = useRef<{ material: { dashOffset: number } } | null>(null);
  useFrame((_, delta) => {
    if (!reduced && ref.current) ref.current.material.dashOffset -= delta * 0.4;
  });
  return (
    <Line
      ref={ref as never}
      points={points as unknown as [number, number, number][]}
      color={signal.normal}
      lineWidth={2}
      dashed
      dashSize={0.04}
      gapSize={0.03}
      transparent
      opacity={0.85}
    />
  );
}

/** Flies the camera to each requested preset (GSAP; an instant cut when motion is reduced). */
function CameraRig({
  request,
  reduced,
  level,
  onZoomLevel,
}: {
  request: CameraRequest;
  reduced: boolean;
  level: ZoomLevel;
  onZoomLevel: (level: 0 | 1) => void;
}) {
  const camera = useThree((s) => s.camera) as PerspectiveCamera;
  const controls = useThree((s) => s.controls) as unknown as Controls | null;
  const flying = useRef(false);

  useEffect(() => {
    if (!controls) return;
    const { position, target } = request.preset;
    if (reduced) {
      camera.position.set(...position);
      controls.target.set(...target);
      controls.update();
      return;
    }
    flying.current = true;
    const tl = gsap.timeline({
      defaults: { duration: 0.8, ease: "power2.inOut" },
      onUpdate: () => controls.update(),
      onComplete: () => void (flying.current = false),
    });
    tl.to(camera.position, { x: position[0], y: position[1], z: position[2] }, 0);
    tl.to(controls.target, { x: target[0], y: target[1], z: target[2] }, 0);
    return () => {
      tl.kill();
      flying.current = false;
    };
  }, [request, reduced, camera, controls]);

  const scratch = useMemo(() => new Vector3(), []);
  useFrame(() => {
    if (!controls || flying.current || level === 2) return;
    const d = scratch.copy(camera.position).distanceTo(controls.target);
    const next = zoomLevelFor(level, d);
    if (next !== level && next !== 2) onZoomLevel(next);
  });
  return null;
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

export default function AnatomyCanvas(props: AnatomyCanvasProps) {
  const start = OVERVIEW.position;
  return (
    <Canvas
      dpr={[1, 1.75]}
      camera={{ position: [...start], fov: 38, near: 0.02, far: 50 }}
      gl={{ antialias: true, powerPreference: "high-performance", alpha: true }}
      aria-hidden="true"
    >
      <hemisphereLight args={["#cfeeff", "#0b1220", 1.2]} />
      <directionalLight position={[3, 5, 2]} intensity={2.2} />
      <directionalLight position={[-3, 1.5, -2.5]} intensity={0.8} color="#a78bfa" />
      <Suspense fallback={null}>
        <Drone {...props} />
      </Suspense>
      <OrbitControls
        makeDefault
        enablePan={false}
        enableDamping={!props.reduced}
        autoRotate={props.level === 0 && !props.reduced}
        autoRotateSpeed={0.6}
        minDistance={0.35}
        maxDistance={4}
        target={[...OVERVIEW.target]}
      />
      <CameraRig
        request={props.camera}
        reduced={props.reduced}
        level={props.level}
        onZoomLevel={props.onZoomLevel}
      />
      <Stats />
    </Canvas>
  );
}

useGLTF.preload(MODEL, false, true);
