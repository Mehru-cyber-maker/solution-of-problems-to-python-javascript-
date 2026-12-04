/**
 * Scripted attack episodes for the mock data source (FR-52). This is display data for the UI only: nothing
 * here sends a packet anywhere. Each episode adds the attacker's decoded frames to the replayed normal flight,
 * then the alert the detector would raise and the Sentinel agent's investigation steps, so every page can
 * be demoed without the backend. Attackers are always on 127.0.0.1 (the local simulation, CLAUDE.md "Safety").
 *
 * Feature names come from dronenet_common.features.FEATURE_NAMES; components from docs/drone-anatomy.md §5.
 */
import type { AgentStep, Alert, MavMessage } from "../types";

/** Length of one scripted cycle; the normal flight loops underneath it. */
export const CYCLE_MS = 60_000;

export interface AttackerEndpoint {
  ip: "127.0.0.1";
  port: number;
  sysId: number;
  compId: number;
}

export type MessageTemplate = Pick<
  MavMessage,
  "msg_id" | "msg_type" | "length" | "payload" | "direction" | "dst_port"
>;

export interface Episode {
  key: string;
  attackType: Alert["attack_type"];
  droneId: number;
  attacker: AttackerEndpoint;
  /** Offset of the first attack frame inside the cycle. */
  startMs: number;
  /** Attack frames: one template per frame, sent every `intervalMs`. */
  frames: MessageTemplate[];
  intervalMs: number;
  /** Delay from the first attack frame to the alert (the detector's latency). */
  alertAfterMs: number;
  /** How many attack frames the alert cites; never more than were sent before `alertAfterMs`. */
  evidenceCount: number;
  score: number;
  modelVersion: string;
  shap: [string, number][];
  components: string[];
  decision: "block_sender" | "monitor";
  /** Investigation story told by the agent steps; the IDs of cited frames are filled in at runtime. */
  analysis: string;
}

const GCS_PORT = 14550;
const dronePort = (drone: number) => 14579 + drone;

function commandLong(drone: number, command: number, p1: number): MessageTemplate {
  return {
    msg_id: 76,
    msg_type: "COMMAND_LONG",
    length: 33,
    direction: "gcs_to_drone",
    dst_port: dronePort(drone),
    payload: {
      target_system: drone,
      target_component: 1,
      command,
      confirmation: 0,
      param1: p1,
      param2: 0,
      param3: 0,
      param4: 0,
      param5: 0,
      param6: 0,
      param7: 0,
    },
  };
}

const MAV_CMD_COMPONENT_ARM_DISARM = 400;
const MAV_CMD_NAV_LAND = 21;

export const EPISODES: readonly Episode[] = [
  {
    key: "inj",
    attackType: "command_injection",
    droneId: 1,
    attacker: { ip: "127.0.0.1", port: 14999, sysId: 42, compId: 1 },
    startMs: 6_000,
    frames: [
      commandLong(1, MAV_CMD_NAV_LAND, 0),
      {
        msg_id: 11,
        msg_type: "SET_MODE",
        length: 6,
        direction: "gcs_to_drone",
        dst_port: dronePort(1),
        payload: { custom_mode: 0x5040000, target_system: 1, base_mode: 157 },
      },
      commandLong(1, MAV_CMD_COMPONENT_ARM_DISARM, 0),
      commandLong(1, MAV_CMD_NAV_LAND, 0),
      commandLong(1, MAV_CMD_COMPONENT_ARM_DISARM, 0),
      commandLong(1, MAV_CMD_NAV_LAND, 0),
    ],
    intervalMs: 200,
    alertAfterMs: 120,
    evidenceCount: 1,
    score: 0.99,
    modelVersion: "rule-unknown_sysid_command",
    shap: [],
    components: ["cmp_fc"],
    decision: "block_sender",
    analysis:
      "Unsigned COMMAND_LONG and SET_MODE frames from sys_id 42, a system ID that is neither a drone nor the GCS, " +
      "sent from a new endpoint 127.0.0.1:14999.",
  },
  {
    key: "flood",
    attackType: "flooding",
    droneId: 2,
    attacker: { ip: "127.0.0.1", port: 15001, sysId: 77, compId: 1 },
    startMs: 21_000,
    frames: Array.from({ length: 60 }, () => ({
      msg_id: 21,
      msg_type: "PARAM_REQUEST_LIST",
      length: 2,
      direction: "gcs_to_drone" as const,
      dst_port: dronePort(2),
      payload: { target_system: 2, target_component: 1 },
    })),
    intervalMs: 50,
    alertAfterMs: 410,
    evidenceCount: 5,
    score: 0.94,
    modelVersion: "mock-xgb-2026-12-04",
    shap: [
      ["msg_rate", 0.71],
      ["iat_std", 0.22],
      ["unknown_sys_id_count", 0.17],
      ["size_mean", -0.06],
    ],
    components: ["cmp_telemetry"],
    decision: "monitor",
    analysis:
      "A burst of PARAM_REQUEST_LIST frames at about 20 per second from sys_id 77; the inter-arrival times have " +
      "collapsed, but no command reached the flight controller.",
  },
  {
    key: "gps",
    attackType: "gps_tampering",
    droneId: 3,
    attacker: { ip: "127.0.0.1", port: 15002, sysId: 3, compId: 1 },
    startMs: 36_000,
    frames: Array.from({ length: 10 }, (_, i) => ({
      msg_id: 33,
      msg_type: "GLOBAL_POSITION_INT",
      length: 28,
      direction: "drone_to_gcs" as const,
      dst_port: GCS_PORT,
      payload: {
        time_boot_ms: 46_000 + i * 200,
        lat: 473_965_000 + 9_000 + i * 1_800,
        lon: 85_440_000 + 12_000 + i * 2_400,
        alt: 508_000,
        relative_alt: 20_000,
        vx: 500,
        vy: 0,
        vz: 0,
        hdg: 9_000,
      },
    })),
    intervalMs: 200,
    alertAfterMs: 260,
    evidenceCount: 2,
    score: 0.97,
    modelVersion: "mock-xgb-2026-12-04",
    shap: [
      ["gps_max_speed", 0.64],
      ["gps_max_residual", 0.41],
      ["endpoints_per_sysid_max", 0.19],
      ["gps_max_accel", 0.12],
    ],
    components: ["cmp_gnss"],
    decision: "block_sender",
    analysis:
      "GLOBAL_POSITION_INT for drone 3 from a second endpoint (127.0.0.1:15002) jumps about 120 m between frames " +
      "200 ms apart, an implied speed far above the airframe's limit.",
  },
  {
    key: "replay",
    attackType: "replay",
    droneId: 1,
    attacker: { ip: "127.0.0.1", port: 15003, sysId: 255, compId: 190 },
    startMs: 50_000,
    frames: Array.from({ length: 8 }, () => ({
      msg_id: 0,
      msg_type: "HEARTBEAT",
      length: 9,
      direction: "gcs_to_drone" as const,
      dst_port: dronePort(1),
      payload: {
        type: 6,
        autopilot: 8,
        base_mode: 0,
        custom_mode: 0,
        system_status: 0,
        mavlink_version: 3,
      },
    })),
    intervalMs: 250,
    alertAfterMs: 520,
    evidenceCount: 3,
    score: 0.91,
    modelVersion: "mock-xgb-2026-12-04",
    shap: [
      ["duplicate_frame_count", 0.58],
      ["seq_repeat_count", 0.33],
      ["unknown_endpoint_count", 0.21],
    ],
    components: ["cmp_fc", "cmp_telemetry"],
    decision: "block_sender",
    analysis:
      "Byte-identical GCS HEARTBEAT frames repeated with old sequence numbers from 127.0.0.1:15003, which is not " +
      "the GCS endpoint.",
  },
];

/** Agent step kinds of one investigation, in order; approval_request only when the decision is to block. */
export function stepPlan(decision: Episode["decision"]): {
  kind: AgentStep["kind"];
  node: string;
}[] {
  return [
    { kind: "thought", node: "plan" },
    { kind: "tool_call", node: "tools" },
    { kind: "tool_result", node: "tools" },
    { kind: "tool_call", node: "tools" },
    { kind: "tool_result", node: "tools" },
    { kind: "analysis", node: "analyse" },
    { kind: "decision", node: "decide" },
    ...(decision === "block_sender"
      ? [{ kind: "approval_request" as const, node: "request_approval" }]
      : []),
    { kind: "report", node: "report" },
    { kind: "final", node: "end" },
  ];
}

/** Gap between consecutive agent steps. */
export const STEP_INTERVAL_MS = 450;
