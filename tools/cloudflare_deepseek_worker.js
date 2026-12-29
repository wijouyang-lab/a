/**
 * Optional 1-File Cloudflare Worker Proxy (Zero Key Exposure in GitHub Pages!)
 *
 * If you want 4-second instant zero-input DeepSeek AI Brain calls for ALL 5,000+ A-share
 * stocks directly from https://wijouyang-lab.github.io/a/diagnose.html:
 *   1. Create a free Cloudflare Worker at https://dash.cloudflare.com/
 *   2. Paste this file, and add Environment Secret: DEEPSEEK_API_KEY = sk-...
 *   3. Paste your Worker URL (e.g. https://cn-ai-brain.<you>.workers.dev) once into
 *      diagnose.html's Worker URL slot — ZERO API key ever leaves Cloudflare!
 */
export default {
  async fetch(request, env) {
    const origin = request.headers.get("Origin") || "";
    const allowed = origin === "https://wijouyang-lab.github.io" || origin.startsWith("http://localhost");
    const cors = {
      "Access-Control-Allow-Origin": allowed ? origin : "https://wijouyang-lab.github.io",
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
    };
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    if (request.method !== "POST") return new Response("Method Not Allowed", { status: 405, headers: cors });
    if (!allowed) return new Response("Forbidden Origin", { status: 403, headers: cors });

    const body = await request.json();
    const model = ["deepseek-chat", "deepseek-flash", "deepseek-reasoner"].includes(body.model)
      ? body.model
      : "deepseek-chat";

    const dsResp = await fetch("https://api.deepseek.com/v1/chat/completions", {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${env.DEEPSEEK_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        model,
        messages: body.messages,
        max_tokens: Math.min(1500, Number(body.max_tokens) || 1200),
        ...(model === "deepseek-reasoner" ? {} : { temperature: 0.25 }),
      }),
    });
    const text = await dsResp.text();
    return new Response(text, {
      status: dsResp.status,
      headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
    });
  },
};
