// Server plans: ask the server to plan (/api/move/plan or /api/demo/plan), show the plan in the
// twin and the transport, and run it only by the id the server issued (/api/move/run), after
// the operator has watched the preview to its end. The browser never builds G-code; the
// server re-checks the plan id, its age and that the machine has not moved.
import { buildProfile } from './motion.js';
import { normPlan } from './api.js';
import { KINDS } from './seqmodel.js';

const AT_START_MM = 0.05;

export function createPlanRunner(ctx) {
  let seq = 0;

  function phasesFor(profile, plan) {
    const stepOf = plan.step_of;
    if (!stepOf || !stepOf.length) return [{ label: plan.title, t: 0 }];
    const out = [];
    let last = -1;
    for (const s of profile.segs) {
      const k = stepOf[s.idx - 1];
      if (k !== last && k != null) {
        const b = plan.blocks && plan.blocks[k];
        out.push({ label: `${k + 1} · ${b ? KINDS[b.kind] : 'step'}`, t: s.t0, step: k });
        last = k;
      }
    }
    return out.length ? out : [{ label: plan.title, t: 0 }];
  }

  /** request: {path, body, title, source, blocks?}; returns the normalized plan. */
  async function request({ path, body, title, source, blocks = null }) {
    const r = await ctx.post(path, body);
    const p = normPlan(r.data, r.error);
    if (!r.ok && !p.why.length) p.why.push(r.error || 'refused');
    const plan = Object.freeze({
      ...p, title, source, blocks, id: `${source}-${++seq}`,
      step_of: r.data && Array.isArray(r.data.step_of) ? r.data.step_of : null,
      made: performance.now(), ttl_s: (r.data && r.data.ttl_s) || 120,
    });
    show(plan);
    return plan;
  }

  function show(plan) {
    ctx.set({ plan });
    if (plan.path.length >= 2) {
      const profile = buildProfile(plan.path, { limits: ctx.limits() });
      ctx.transport.load({ id: plan.id, title: plan.title, profile, phases: phasesFor(profile, plan), kind: 'plan', plan });
    } else ctx.transport.clear();
  }

  function clear() {
    if (ctx.getState().plan) ctx.set({ plan: null });
    if (ctx.transport.track && ctx.transport.track.kind === 'plan') ctx.transport.clear();
  }

  /** Why the current plan cannot run now ('' = it can). */
  function blocker(plan = ctx.getState().plan) {
    const tw = ctx.getState().twin;
    if (!plan) return 'Preview first';
    if (!plan.ok || !plan.plan_id) return plan.why[0] || 'The server refused this plan';
    if (plan.running) return 'Running';
    if (!tw || !tw.connected) return 'Not connected';
    if (tw.tripped) return 'Stopped: Re-arm, then Home';
    if (tw.busy || (tw.motion && tw.motion.kind !== 'jog')) return 'Machine is busy';
    if ((performance.now() - plan.made) / 1000 > plan.ttl_s - 5) return 'Plan expired: Preview again';
    const s = plan.path[0];
    if (tw.mpos && s) {
      const d = Math.hypot(s[0] - tw.mpos[0], s[1] - tw.mpos[1], s[2] - tw.mpos[2]);
      if (d > AT_START_MM) return `Machine moved ${d.toFixed(2)} mm since planning: Preview again`;
    }
    if (!ctx.transport.watched(plan.id)) return 'Watch the preview to its end first';
    return '';
  }

  async function run() {
    const plan = ctx.getState().plan;
    const why = blocker(plan);
    if (why) { ctx.refuse(`run ${plan ? plan.title : ''}`, why); return false; }
    const r = await ctx.act('/api/move/run', { plan_id: plan.plan_id }, { what: `run ${plan.title}` });
    if (r.ok) ctx.set({ plan: { ...plan, running: true, startedAt: performance.now() } });
    return r.ok;
  }

  return { request, show, clear, blocker, run };
}
