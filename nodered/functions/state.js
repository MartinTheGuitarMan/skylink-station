// GET /state: link model counters, used to check point accounting (C8).
const st = flow.get('st');
// buffered_by: points per stream the buffer holds right now (C8 "in flight"); dropped_by: overflow drops per stream.
const by = {};
if (st) for (const b of st.buffer) by[b.stream] = (by[b.stream] || 0) + b.t.length;
msg.payload = st ? { run: st.run, up: st.up, clock: st.clock, buffered_now: st.bufPts, n: st.n,
                     buffered_by: by, dropped_by: st.dropped_by || {} } : { configured: false };
msg.statusCode = 200;
return msg;
