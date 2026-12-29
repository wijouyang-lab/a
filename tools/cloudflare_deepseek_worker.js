function safeEq(a, b) {
  const sa = String(a || "");
  const sb = String(b || "");
  let diff = sa.length ^ sb.length;
  const len = Math.max(sa.length, sb.length);
  for (let i = 0; i < len; i++) {
    diff |= (sa.charCodeAt(i % Math.max(1, sa.length)) || 0) ^ (sb.charCodeAt(i % Math.max(1, sb.length)) || 0);
  }
  return diff === 0 && sa.length > 0;
}

export default {
  async fetch(request, env) {
    const origin = request.headers.get("Origin") || "";
    const allowed =
      origin === "https://wijouyang-lab.github.io" ||
      origin.startsWith("http://localhost") ||
      origin.startsWith("http://127.0.0.1");

    const cors = {
      "Access-Control-Allow-Origin": allowed ? origin : "https://wijouyang-lab.github.io",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, X-Access-Password",
    };

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }

    if (request.method === "GET") {
      return new Response(
        JSON.stringify({
          ok: true,
          service: "invest-terminal-cn-deepseek-worker",
          deepseek_key_configured: Boolean(env.DEEPSEEK_API_KEY),
          password_lock_enabled: Boolean(env.ACCESS_PASSWORD),
        }),
        { status: 200, headers: { ...cors, "Content-Type": "application/json; charset=utf-8" } }
      );
    }

    if (request.method !== "POST") {
      return new Response(JSON.stringify({ error: "Method Not Allowed" }), {
        status: 405,
        headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
      });
    }

    if (!allowed) {
      return new Response(JSON.stringify({ error: "Forbidden Origin" }), {
        status: 403,
        headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
      });
    }

    if (!env.DEEPSEEK_API_KEY) {
      return new Response(JSON.stringify({ error: "Missing DEEPSEEK_API_KEY secret" }), {
        status: 500,
        headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
      });
    }

    if (env.ACCESS_PASSWORD) {
      const provided = request.headers.get("X-Access-Password") || "";
      if (!safeEq(provided, env.ACCESS_PASSWORD)) {
        return new Response(JSON.stringify({ error: "Invalid ACCESS_PASSWORD (401)" }), {
          status: 401,
          headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
        });
      }
    }

    let body;
    try {
      body = await request.json();
    } catch (_) {
      return new Response(JSON.stringify({ error: "Invalid JSON body" }), {
        status: 400,
        headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
      });
    }

    const reqModel = ["deepseek-chat", "deepseek-flash", "deepseek-reasoner"].includes(body.model)
      ? body.model
      : "deepseek-chat";
    const models = reqModel === "deepseek-flash" ? ["deepseek-flash", "deepseek-chat"] : [reqModel];

    let lastStatus = 502;
    let lastText = JSON.stringify({ error: "Upstream DeepSeek error" });

    for (const model of models) {
      const payload = {
        model,
        messages: Array.isArray(body.messages) ? body.messages.slice(0, 6) : [],
        max_tokens: Math.min(1600, Math.max(200, Number(body.max_tokens) || 1300)),
      };
      if (model !== "deepseek-reasoner") payload.temperature = 0.25;

      const dsResp = await fetch("https://api.deepseek.com/v1/chat/completions", {
        method: "POST",
        headers: {
          "Authorization": "Bearer " + env.DEEPSEEK_API_KEY,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });

      lastStatus = dsResp.status;
      lastText = await dsResp.text();
      if (dsResp.ok) {
        return new Response(lastText, {
          status: 200,
          headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
        });
      }
      if (dsResp.status !== 400 && dsResp.status !== 404) break;
    }

    return new Response(lastText, {
      status: lastStatus,
      headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
    });
  },
};
