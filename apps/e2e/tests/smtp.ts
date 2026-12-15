import { connect } from "node:net";
import { createInterface } from "node:readline";

/** Delivers one email, without any of what a test does not need. */
export async function sendEmail(
  server: { host: string; port: number },
  from: string,
  to: string,
  headers: Record<string, string>,
  body: string,
): Promise<void> {
  const socket = connect(server);
  socket.setTimeout(20_000, () => socket.destroy(new Error("The mail server did not answer")));
  const failed = new Promise<never>((_, reject) => socket.once("error", reject));
  const lines = createInterface({ input: socket })[Symbol.asyncIterator]();

  async function answer(expected: string) {
    for (;;) {
      const { value, done } = await Promise.race([lines.next(), failed]);
      if (done || !value.startsWith(expected)) throw new Error(`Unexpected answer: ${value}`);
      if (value[3] !== "-") return;
    }
  }

  const all = { From: from, To: to, Date: new Date().toUTCString(), ...headers };
  const head = Object.entries(all).map(([name, value]) => `${name}: ${value}`);
  const message = [...head, "", ...body.split("\n")].join("\r\n");
  try {
    await answer("220");
    for (const [command, expected] of [
      ["EHLO e2e", "250"],
      [`MAIL FROM:<${from}>`, "250"],
      [`RCPT TO:<${to}>`, "250"],
      ["DATA", "354"],
      [`${message}\r\n.`, "250"],
      ["QUIT", "221"],
    ] as const) {
      socket.write(`${command}\r\n`);
      await answer(expected);
    }
  } finally {
    socket.destroy();
  }
}
