// Reliable external cron dispatcher for kz-taf-logger and kz-fogcast.
// Deploy on Cloudflare Workers (free tier) with secret GH_PAT (fine-grained token: Actions read/write).

async function dispatch(env, repo, workflow, inputs) {
  const url = `https://api.github.com/repos/${env.GH_OWNER}/${repo}/actions/workflows/${workflow}/dispatches`;
  const body = inputs ? { ref: "main", inputs } : { ref: "main" };
  const res = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_PAT}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "kz-fogcast-cron-dispatcher/1.0",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`dispatch ${repo}/${workflow} failed (${res.status}): ${text}`);
  }
}

export default {
  async scheduled(event, env, ctx) {
    const now = new Date(event.scheduledTime);
    const hour = now.getUTCHours();
    const minute = now.getUTCMinutes();

    const tasks = [
      // Poll METAR/TAF every 15 min (collect.py handles NWP automatically on 05/11/17/23Z)
      dispatch(env, "kz-taf-logger", "collect.yml", { with_nwp: false }),
    ];

    // Trigger live inference at :15 and :45 on 05, 11, 17, 23 UTC
    if ([5, 11, 17, 23].includes(hour) && [15, 45].includes(minute)) {
      tasks.push(dispatch(env, "kz-fogcast", "live-inference.yml"));
    }

    ctx.waitUntil(Promise.all(tasks));
  },
};
