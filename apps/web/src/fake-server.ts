import { vi } from "vitest";
import type { Role } from "./api";

/** For tests. Answers for "METHOD /path", with JSON or by a function. Everything else is an empty
 * list. The result contains what was sent. */
export function fakeServer(role: Role, answers: Record<string, unknown>) {
  const all: Record<string, unknown> = {
    "GET /api/v1/auth/me": {
      id: "1",
      email: "mina@example.com",
      name: "Mina",
      role,
      is_active: true,
      all_projects: true,
      customer_org: null,
    },
    ...answers,
  };
  const sent: { call: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const call = `${request.method} ${new URL(request.url).pathname}`;
    if (request.method !== "GET") {
      const text = await request.text();
      sent.push({ call, body: text ? (JSON.parse(text) as unknown) : undefined });
    }
    const answer = call in all ? all[call] : [];
    return answer instanceof Function ? (answer as () => Response)() : Response.json(answer);
  });
  vi.stubGlobal(
    "EventSource",
    class {
      close() {}
    },
  );
  return { answers: all, sent };
}
