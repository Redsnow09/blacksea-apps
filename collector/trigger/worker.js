// Cloudflare Worker, cron "*/10 * * * *": starts the "Collect outage schedules" workflow on time.
// Secret GH_TOKEN: a fine-grained GitHub token for this repository only, permission "Actions: read and write".
const RUN = "https://api.github.com/repos/Redsnow09/blacksea-apps/actions/workflows/collect.yml/dispatches";

export default {
  async scheduled(event, env) {
    const r = await fetch(RUN, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "lampochka-trigger",
      },
      body: JSON.stringify({ ref: "main" }),
    });
    if (!r.ok) throw new Error(`GitHub answered ${r.status}: ${(await r.text()).slice(0, 200)}`);
  },
};
