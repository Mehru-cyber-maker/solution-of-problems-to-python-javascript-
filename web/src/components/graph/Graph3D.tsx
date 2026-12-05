"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import ForceGraph3D, { type ForceGraphMethods } from "react-force-graph-3d";
import {
  AdditiveBlending,
  BoxGeometry,
  CanvasTexture,
  Group,
  Mesh,
  MeshLambertMaterial,
  OctahedronGeometry,
  SphereGeometry,
  Sprite,
  SpriteMaterial,
  type Texture,
} from "three";

import type { GraphData, GraphLink, GraphNode } from "@/lib/graph/graph";

import { graphCaption } from "./labels";

const CYAN = "#22d3ee";
const RED = "#ff5c70";
const INK = "#e6edf8";

/** Shared geometry and textures: built once, not per node. */
function useAssets() {
  return useMemo(() => {
    const halo = (() => {
      const c = document.createElement("canvas");
      c.width = c.height = 128;
      const g = c.getContext("2d");
      if (g) {
        const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
        grad.addColorStop(0, "rgba(255,92,112,0.85)");
        grad.addColorStop(0.35, "rgba(255,92,112,0.35)");
        grad.addColorStop(1, "rgba(255,92,112,0)");
        g.fillStyle = grad;
        g.fillRect(0, 0, 128, 128);
      }
      return new CanvasTexture(c);
    })();
    return {
      halo,
      sphere: new SphereGeometry(4, 20, 14),
      box: new BoxGeometry(8, 5, 8),
      octa: new OctahedronGeometry(6),
      cyan: new MeshLambertMaterial({ color: CYAN, emissive: "#0a3a44" }),
      red: new MeshLambertMaterial({ color: RED, emissive: "#5a1020" }),
      grey: new MeshLambertMaterial({ color: "#8c9ab2" }),
    };
  }, []);
}

function textSprite(text: string, color: string): Sprite {
  const c = document.createElement("canvas");
  const g = c.getContext("2d");
  const font = "600 34px Inter, system-ui, sans-serif";
  if (g) g.font = font;
  const w = Math.ceil((g?.measureText(text).width ?? 200) + 24);
  c.width = w;
  c.height = 48;
  if (g) {
    g.font = font;
    g.fillStyle = "rgba(6,10,18,0.75)";
    g.fillRect(0, 0, w, 48);
    g.fillStyle = color;
    g.textBaseline = "middle";
    g.fillText(text, 12, 25);
  }
  const map: Texture = new CanvasTexture(c);
  const sprite = new Sprite(new SpriteMaterial({ map, depthWrite: false, transparent: true }));
  sprite.scale.set(w / 6, 8, 1);
  return sprite;
}

/**
 * The 3D force graph (react-force-graph-3d). Flagged senders are red octahedra with a glow and a ⚠ label;
 * drones are spheres, the GCS a box, unknown senders grey spheres. Link width and particles follow the
 * message rate; particles stop with reduced motion.
 */
export default function Graph3D({
  data,
  rateVersion,
  reduced,
  selected,
  onSelect,
}: {
  data: GraphData;
  rateVersion: number;
  reduced: boolean;
  selected: string | null;
  onSelect: (id: string | null) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const fg = useRef<ForceGraphMethods<GraphNode, GraphLink> | undefined>(undefined);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const assets = useAssets();

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => {
      if (e) setSize({ w: Math.floor(e.contentRect.width), h: Math.floor(e.contentRect.height) });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const charge = fg.current?.d3Force("charge");
    if (charge && typeof charge.strength === "function") charge.strength(-220);
  }, [data]);

  useEffect(() => {
    if (!selected || !fg.current) return;
    const n = data.nodes.find((x) => x.id === selected);
    if (!n || n.x === undefined || n.y === undefined || n.z === undefined) return;
    const d = 1 + 90 / Math.max(1, Math.hypot(n.x, n.y, n.z));
    fg.current.cameraPosition(
      { x: n.x * d, y: n.y * d, z: n.z * d },
      { x: n.x, y: n.y, z: n.z },
      reduced ? 0 : 800,
    );
  }, [selected, data, reduced]);

  const nodeObject = useMemo(
    () => (n: GraphNode) => {
      const group = new Group();
      const mat = n.flagged ? assets.red : n.role === "sender" ? assets.grey : assets.cyan;
      const geo = n.flagged ? assets.octa : n.role === "gcs" ? assets.box : assets.sphere;
      group.add(new Mesh(geo, mat));
      if (n.flagged) {
        const glow = new Sprite(
          new SpriteMaterial({
            map: assets.halo,
            blending: AdditiveBlending,
            depthWrite: false,
            transparent: true,
          }),
        );
        glow.scale.set(34, 34, 1);
        group.add(glow);
      }
      const label = textSprite(graphCaption(n), n.flagged ? RED : INK);
      label.position.set(0, 11, 0);
      group.add(label);
      return group;
    },
    // The layout caches each node's object; a new accessor (on every new data object, i.e. when a node is
    // added or flagged) makes it rebuild them, so a sender turns red the moment it is flagged.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [assets, data],
  );

  // New accessor identities once a second make the library re-read the rates (widths, particles).
  const linkWidth = useMemo(
    () => (l: GraphLink) => (rateVersion >= 0 ? Math.min(3, 0.4 + Math.sqrt(l.rate) / 4) : 1),
    [rateVersion],
  );
  const particles = useMemo(
    () => (l: GraphLink) => (reduced || rateVersion < 0 ? 0 : Math.min(8, Math.ceil(l.rate / 12))),
    [reduced, rateVersion],
  );

  return (
    <div ref={box} className="absolute inset-0" data-testid="graph-3d">
      {size.w > 0 ? (
        <ForceGraph3D<GraphNode, GraphLink>
          ref={fg}
          graphData={data}
          width={size.w}
          height={size.h}
          backgroundColor="rgba(0,0,0,0)"
          showNavInfo={false}
          nodeId="id"
          nodeThreeObject={nodeObject}
          nodeLabel={() => ""}
          linkColor={(l: GraphLink) => (l.flagged ? RED : "rgba(148,175,230,0.55)")}
          linkWidth={linkWidth}
          linkDirectionalParticles={particles}
          linkDirectionalParticleWidth={(l: GraphLink) => (l.flagged ? 2.6 : 1.6)}
          linkDirectionalParticleColor={(l: GraphLink) => (l.flagged ? RED : CYAN)}
          linkDirectionalParticleSpeed={0.006}
          cooldownTicks={reduced ? 0 : 120}
          warmupTicks={reduced ? 120 : 0}
          enableNodeDrag={!reduced}
          onNodeClick={(n: GraphNode) => onSelect(n.id)}
          onBackgroundClick={() => onSelect(null)}
        />
      ) : null}
    </div>
  );
}
