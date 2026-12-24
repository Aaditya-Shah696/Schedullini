import { api } from "../api/client";
import { usePlanStore } from "../state/planStore";
import { demoSession } from "./demo";

export const DEFAULT_DEMO_MAJOR = "Computer Science";

export interface DemoInfo {
  enabled: boolean;
  majors: string[];
}

/** Whether this deployment offers the demo; "no" if the server can't say. */
export async function fetchDemoInfo(): Promise<DemoInfo> {
  try {
    const info = await api.get<Partial<DemoInfo>>("/api/demo");
    return { enabled: info.enabled === true, majors: info.majors ?? [] };
  } catch {
    return { enabled: false, majors: [] };
  }
}

/** Start over as a new sample student in `major`, with a generated plan. */
export async function startDemo(major: string): Promise<void> {
  const { token } = await api.post<{ token: string }>("/api/demo", { major });
  usePlanStore.getState().reset();
  demoSession.start(token);
  await usePlanStore.getState().generate();
}
