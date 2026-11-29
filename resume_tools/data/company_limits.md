# Known company application limits

Shipped with the agent and read together with your data/company_rules.md (your file wins: add a line there to
override). Sources: alecswang/please-hire-me data/ats-field-notes.md (MIT), from about 200 real applications,
2026. Limits change; when a form shows a different limit, put the real one in company_rules.md.

## Machine-readable rules
<!-- limit: Company[, Alias...] | max: N | days: D | reason -->
- limit: OpenAI | max: 5 | days: 180 | OpenAI accepts 5 applications in any 180-day span (banner on every req)
- limit: Cognition | max: 1 | days: 90 | Cognition: 1 application per 3 months across the whole board
- limit: Mercor | max: 2 | days: 60 | Mercor: 2 applications per 60 days
- limit: ElevenLabs | max: 1 | days: 90 | ElevenLabs: 90 days between applications
- limit: Thinking Machines | max: 1 | days: 180 | Thinking Machines: evergreen roles at most once every 6 months
- limit: IMC, IMC Trading | max: 1 | days: 365 | IMC: 1 application per role per year
- cap: Akuna, Akuna Capital | max: 1 | Akuna: applying to one tech or quant role forfeits the rest that season
