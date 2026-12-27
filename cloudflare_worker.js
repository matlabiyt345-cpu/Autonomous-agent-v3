// Telegram -> GitHub Actions trigger + approval-button relay.
//
// Env vars (Worker -> Settings -> Variables):
//   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GH_OWNER, GH_REPO, GH_PAT (repo/actions write)
//   WEBHOOK_SECRET   (optional but recommended: same value as setWebhook ?secret_token=)
// KV namespace binding (needed only for approval buttons): APPROVALS
//
// Telegram always gets HTTP 200 (non-200 makes Telegram retry the same update forever).

async function sha256Hex(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function tg(env, method, body) {
  return fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

const reply = (env, chatId, text) => tg(env, "sendMessage", { chat_id: chatId, text: text.slice(0, 3900) });

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    // Runner polls this to learn which approval button was tapped.
    if (request.method === "GET" && url.pathname === "/approval") {
      if (!env.APPROVALS) return new Response("KV binding APPROVALS missing", { status: 501 });
      const nonce = url.searchParams.get("nonce") || "";
      const key = url.searchParams.get("key") || "";
      if (!/^[a-f0-9]{6,32}$/.test(nonce) || key !== (await sha256Hex(env.TELEGRAM_BOT_TOKEN || "x"))) {
        return new Response("forbidden", { status: 403 });
      }
      return new Response((await env.APPROVALS.get(`ap:${nonce}`)) || "pending");
    }

    if (request.method !== "POST") return new Response("OK");

    if (env.WEBHOOK_SECRET && request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) {
      return new Response("forbidden", { status: 403 });
    }

    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("bad json");
    }
    const chatOk = (id) => String(id) === String(env.TELEGRAM_CHAT_ID);

    // Inline-button taps (approval gate)
    const cb = update.callback_query;
    if (cb) {
      if (!chatOk(cb.message?.chat?.id)) return new Response("Ignored");
      const m = /^agent_approve_(yes|no):([a-f0-9]{6,32})$/.exec(cb.data || "");
      let note = "Unknown button";
      if (m && env.APPROVALS) {
        await env.APPROVALS.put(`ap:${m[2]}`, m[1], { expirationTtl: 900 });
        note = m[1] === "yes" ? "Approved." : "Blocked.";
      } else if (m) {
        note = "Worker has no APPROVALS KV binding";
      }
      await tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text: note });
      return new Response("OK");
    }

    const msg = update.message;
    if (!msg || !chatOk(msg.chat?.id)) return new Response("Ignored");

    // "/run@MyBot task" -> "/run task"
    const text = (msg.text || "").trim().replace(/^(\/\w+)@\w+/, "$1");
    if (!text.startsWith("/")) return new Response("OK");

    const sp = text.indexOf(" ");
    const cmd = (sp === -1 ? text : text.slice(0, sp)).toLowerCase();
    const rest = sp === -1 ? "" : text.slice(sp + 1).trim();

    if (cmd === "/start" || cmd === "/help") {
      await reply(env, msg.chat.id, "Send: /run <task>\nOptional model: /run deepseek|gemini|groq|fast|strong <task>\nNo PR (leave files in outputs/): /run --nopr <task>");
      return new Response("OK");
    }
    if (cmd !== "/run") {
      await reply(env, msg.chat.id, "Unknown command. Send /run <task>");
      return new Response("OK");
    }
    if (!rest) {
      await reply(env, msg.chat.id, "Usage: /run <task>");
      return new Response("OK");
    }

    // /run [deepseek|gemini|groq|fast|strong] [--nopr] <task>
    let mode = "auto";
    let gitMode = "pr";
    let task = rest;
    for (;;) {
      const m = /^(deepseek|gemini|groq|fast|strong)\s+(.+)$/is.exec(task);
      const f = /^--nopr\s+(.+)$/is.exec(task);
      if (m) { mode = m[1].toLowerCase(); task = m[2].trim(); }
      else if (f) { gitMode = "none"; task = f[1].trim(); }
      else break;
    }

    const gh = await fetch(`https://api.github.com/repos/${env.GH_OWNER}/${env.GH_REPO}/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_PAT}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "cf-agent-trigger",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ event_type: "telegram_command", client_payload: { task, mode, git_mode: gitMode } }),
    });
    if (gh.status === 204) {
      await reply(env, msg.chat.id, "Triggered. The agent will message you when it starts.");
    } else {
      await reply(env, msg.chat.id, `GitHub dispatch failed (${gh.status}). Check GH_PAT / GH_OWNER / GH_REPO.\n${(await gh.text()).slice(0, 300)}`);
    }
    return new Response("OK");
  },
};
