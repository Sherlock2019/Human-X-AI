# HumanXai · Dana Industrial Digital Engineer

**From human expertise to intelligent decisions and predicted consequences.**

An AI digital engineer for a semiconductor fab. It learns from a senior engineer, diagnoses yield
problems even when sensor data is missing or contradictory, and **simulates the consequences of every
corrective action before anyone acts**. It is built on Aitomatic's **Dana** framework (the reasoning core
is a real `.na` program run by the Dana runtime) and the **ACM, Action-Consequence Model** (from
[ACM-V2](https://github.com/Sherlock2019/ACM)).

> Proof of concept. Every measurement, prediction and dollar figure is **synthetic**. This is not a
> product of Aitomatic and is not endorsed by them.

© 2026 Dzoan Nguyen Tran. All rights reserved. See [LICENSE](LICENSE).

**Quick start:** `./start.sh`, then open http://127.0.0.1:9350 (details in [Quickstart](#quickstart)).

---

## 1 · The problem to be solved

A fab line's yield drops from 98% to 82%. Every hour of hesitation scraps wafers; every unnecessary stop
costs production. Today:

- **Expertise retires.** The engineer who "just knows" that an edge-ring pattern plus a probe/controller
  disagreement means calibration drift has 30 years of experience. That knowledge is not written anywhere.
- **Plant data is never clean.** Sensors drop readings, freeze, spike, and two systems report different
  temperatures for the same chamber.
- **Generic AI agents answer, they don't foresee.** An LLM says what the documentation says. It does not
  predict what an action will do to yield, cost and downtime. It guesses when data is missing, and it
  happily suggests unsafe shortcuts.

### Same incident, two answers

*Synthetic demo incident INC-DEMO (Fab 01 · Line 03 · ETCH-07). The "generic AI" answers are the
typical behaviour of a generic assistant, encoded as the scripted stand-in used in the evaluation; they
are not a recorded LLM session.*

| Question | Generic AI agent | HumanXai (Dana + ACM) |
|---|---|---|
| Why did yield drop to 82%? | "Most often chamber contamination: clean the chamber." | **Temperature calibration drift (87%)**. Rules R-D1 (edge-ring defects) and R-D2 (probe vs controller disagree by +3.7 °C → trust the probe) fired. |
| Can we trust it with missing data? | Uses whatever data is there, without saying what is missing. | Data completeness is 91%: the controller thermocouple has 19 of 48 readings missing and the two sources disagree. A rule whose data is missing is reported as **unknown**, never as a pass. |
| What should we do? | "Adjust the temperature setpoint to compensate." | Setpoint change **blocked** (SC-1, no engineering change). Continuing is **blocked** too (SC-2, predicted 82.6% < 85% scrap limit). **Controlled recalibration**: predicted 94.4% yield, $6,824 loss, 20 min downtime, $16,338 saved vs continuing. |
| What happens after? | Nothing is checked. | The approved plan is executed once in the simulated fab. Actual yield 94.7% vs predicted 94.4% → **MATCH**. The consequence model is recalibrated. |

## 2 · The solution

A **digital engineer** with four parts:

| Part | What it does | Where |
|---|---|---|
| **Create your digital twin expert** (was Knowledge Capture Studio) | A job description first (role, tasks, workflow, results, tools, success, failure, a KPI per workflow step), then an interview with 6 questions and turns the answers into diagnostic rules, causal relationships, actions, safety constraints, consequence models and evaluation criteria. **The expert approves each item before Dana may use it.** | `backend/app/knowledge.py`, UI *Create your digital twin expert* |
| **Train & validate** | Supervised training with a validation gate per workflow step, golden data + model settings, RLHF-style preference learning | `backend/app/training.py`, UI *Train & validate* |
| **Data Readiness Agent** | Finds missing, frozen, spiking and conflicting sensor data, scores completeness and trust, and turns raw data into features (unknown stays unknown). | `backend/app/readiness.py` |
| **Dana digital engineer** | Root-cause reasoning from approved expert rules. A pure symbolic Dana program, so every conclusion cites its rule. | `backend/dana/digital_engineer.na` |
| **ACM consequence engine** | Simulates every action over the shift on a copy of the estimated chamber state. It predicts yield, loss, downtime, risk and confidence, checks engineering constraints, recommends the cheapest safe action, binds human approval to one exact plan, executes it once, compares predicted with actual and learns. | `backend/app/acm.py` |

Plus a **Simulation** page (what a plant manager or CEO watches) and an **Evaluation** dashboard that
scores three approaches on the same reproducible incidents.

**What it is not:** not a RAG chatbot, not connected to a real fab, not a trained model.

## 3 · For who

| User | Uses it to | |
|---|---|---|
| Fab / process engineers on shift | Get a diagnosis they can verify and a simulated comparison of actions before touching the tool | |
| Senior experts near retirement | Pass on 30 years of judgement as reviewable knowledge, not as a document nobody reads | |
| Plant managers, CEOs | See the whole decision (data → cause → options → consequences → approval → result) in one screen | |
| Industrial AI vendors (e.g. Aitomatic and its partners) | Show customers consequence-aware domain-expert agents, a differentiator against generic AI platforms | *target users are a draft hypothesis* |

## 4 · How

### Where ACM fits

```
Human expert            teaches knowledge and decision-making     → Create your digital twin expert (expert-approved)
      ↓
Dana                    understands the problem, proposes actions → digital_engineer.na: ranked causes;
      ↓                                                             first-line action per plausible cause + generic options
ACM                     predicts the consequences of each action  → yield · loss · downtime · risk · confidence · constraints
      ↓
Decision optimization   selects the action that best achieves     → min risk-penalised loss over safe, modelled actions
                        the desired outcome                         → human approval of that exact plan
```

### Full architecture

```
Synthetic fab (fab.py)        equipment · sensors · lots · wafer maps · HIDDEN ground truth
        │ observations only
Data Readiness Agent          missing · frozen · spikes · conflicting sources → features + trust
        │
Dana digital engineer         digital_engineer.na (Dana runtime) ← approved expert rules
        │ ranked causes, evidence, unknowns, confidence
ACM consequence engine        per action: copy state → expert consequence model → simulate 8 h shift
        │ yield · loss · downtime · risk · confidence · constraint checks · recommendation
Human approval                bound to one exact plan (hash of action + prediction + knowledge version)
        │ execute once (in simulation)
Measure & learn               predicted vs actual, expert criteria, calibration of the consequence model
```

### Workflow in the demo

1. **Simulation** (left sidebar, 7 steps with live status) gives the trained task to the Dana digital twin and loads incident INC-DEMO: yield 82.5%, completeness 91%, the anomaly badge.
2. The Data Readiness Agent shows the gaps and the +3.7 °C disagreement between the probe and the controller.
3. Dana diagnoses calibration drift and cites rules R-D1 and R-D2.
4. ACM's **Consequence Assessment** (same layout as the ACM-V2 assessment page): goal and pre-check
   (success criteria, intended benefits, possible negative effects, missing information), then
   *Run simulation* → the ACM recommendation, predicted change across connected objects (graph + list),
   the live 2D view (P1–Pn, replay), a side-by-side comparison of Dana's proposals, and one card per plan.
   Unsafe plans are blocked, with the constraint that blocks them.
5. You approve the recommended plan, then execute it once and see predicted vs actual, plus what was learned.
6. Three live questions: *Why did yield drop? Can we trust the diagnosis? What if we continue?*
7. **Create your digital twin expert**: check the job description (workflow steps and their KPI targets), fill in the sample interview, extract it, approve a few items, and watch
   the Simulation change. For example, the new constraint "never continue when probe and controller
   disagree by more than 3 °C" adds a block.
8. **Evaluation**: 60 seeded incidents, three approaches, scores computed against the ground truth.

### Train & validate: supervised learning, golden data, RLHF-style feedback

1. **Job description → gates.** Each workflow step of the job description points to one measurable KPI with a
   target (root-cause accuracy, best action among the proposals, consequence accuracy, unsafe = 0, optimal
   action, loss vs best). These are the validation gates.
2. **Checkpoint at every step of every case.** The digital twin runs on 40 labelled training incidents (seeds
   2000–2039). The labels are the synthetic fab's hidden ground truth: injected data faults, true cause, actual
   yield of every action. Each of the 7 workflow steps of each case is checked: (1) every data fault found with
   no false alarm, (2) right cause, (3) best action proposed, (4) predicted yield within 2 points, (5) no
   unsafe plan, (6) best plan, (7) loss within 1.5% of the best. The page shows the wrong-step count per step
   and per iteration, a case × step grid, and every wrong step in words, marked as either the case's first
   wrong step or one that follows from it.
3. **Fix the earliest wrong step with its own learner.** Data readiness tunes the spike threshold. Diagnosis
   tunes the thresholds and weights of the expert's rules (greedy search on the labels). Proposals tune the
   plausibility cut-off. Steps 4–7 fit ACM's process model by least squares on the actual yields. A rule or
   threshold fix is kept only if it lowers its step's wrong cases without adding wrong steps. A process-model
   step is kept only if it lowers the prediction error by at least 0.5% without breaking an earlier step.
   After each iteration the gates are measured on 30 separate validation incidents (seeds 3000–3029). The best
   iteration is kept (all gates pass, then fewest wrong steps, then lowest error); training stops after 2
   iterations without a better model.
   **Measured result** (default targets):

   | Iteration | Change | Wrong steps |
   |---|---|---|
   | 0 (expert) | 2 gates fail (optimal 90% < 93%, loss vs best 101.6%) | 13 |
   | 1 | Diagnosis: R-D4 `edge_ratio < 1.6 → 1.68` (RF backup rule when the RF sensor is frozen) | 12 |
   | 2 | Proposals: cut-off 0.10 → 0.06 | 11 |
   | 3–4 | Process-model fit; all 7 gates pass (93.3%, 101.2%) | 9, then 10 |

   About 20 s in all. The 10 wrong steps left come from 4 cases, each listed for the expert (e.g. INC-2031:
   RF sensor frozen and the wafer looks like an MFC fault, so the diagnosis is wrong and every later step
   follows). The default targets were set just above the untrained baseline; edit them in the job description.
4. **👤 Human review, part 1: revise the AI's choices (step 5).** The expert has the last word. *Keep this*
   on any column of the checkpoint table keeps that iteration instead of the AI's ★. *Revise the AI's
   choices* lists every value training may change (rule thresholds and weights, proposal cut-off, spike
   threshold, process model), showing the expert's value, the AI's choice, the value kept now, and an input for
   yours. *Re-check with my values* checks every step of every training case and every validation gate
   again. The result becomes a new 👤 iteration and is kept; any revision cancels an earlier approval. The
   saved model settings record `kept_by` and every human revision.
   **Human review, part 2: approve.** Passing gates is not enough. The expert sees every
   process-model parameter, expert value → trained value, with changes over 25% flagged. They spot-check 5
   validation cases (true cause vs diagnosis, the twin's action vs the best one, predicted vs actual yield),
   then approve or reject, with their name and a comment. The approval is tied to that training run (a hash of
   its parameters), so a new run needs a new review.
5. **Golden data + model settings.** Saving is refused until every gate passes **and** the run is approved
   (`approved_by`, `approved_at` and the comment go into the model settings). Saving writes
   `backend/data/golden/golden_set.json` (the validation cases with labels and the approved answers),
   `backend/data/model_settings.json` and `model_history.json`; the Simulation then predicts with the trained model.
6. **RLHF-style learning.** On the Simulation page a reviewer says which plan they prefer ("P2 over P1, because…";
   blocked plans are excluded). A Bradley–Terry update moves two policy weights (risk, downtime) in the
   decision objective towards those preferences. It is only **proposed** if every gate still passes.
7. **👤 Human approval of the policy change (step 8).** The proposal (old → new weights, agreement with the
   preferences, gates) waits on the Train & validate page; it goes live only on *Approve & apply*. *Reject*
   keeps the current policy, and both decisions are logged with the reviewer's name. Honest scope: a
   small preference model on two weights, not neural-network RLHF; if no weight setting can satisfy a
   preference (a plan that costs more *and* stops longer at the same risk), the policy is left unchanged and the
   page says so.

### Human Incentives *(draft model)*

The expert who creates and trains a digital engineer is paid for it: **70% of the current salary of the
equivalent human role**, for the digital engineer they trained, once it reaches full operation. The
**Human Incentives** tab (top menu, after Evaluation) shows the trainer, the equivalent role, an editable salary
(placeholder $150,000/year → $105,000/year, $8,750/month), and the training milestones that define
"full operation" in this demo: approved rules, constraints, consequence models and evaluation criteria,
plus at least one outcome validated as predicted vs actual. Until every milestone is reached, the
incentive shows as *in training*. No payment is made by the app. The amounts, the payout period and the
definition of full operation are placeholders to agree with each company.

### Evaluation (computed, 60 seeded incidents, seeds 1000–1059)

| KPI | Generic AI (stand-in) | Dana | Dana + ACM |
|---|---|---|---|
| Root-cause accuracy | 58% | 100% | 100% |
| Engineering constraint compliance | 82% | 100% | 100% |
| Consequence prediction accuracy (±2 pts) | 3% | 90% | 95% |
| Optimal action selection | 42% | 90% | 97% |
| Unsafe recommendations | 18% | 0% | 0% |
| Average actual loss / incident (oracle $7,891) | $13,415 | $8,188 | $7,944 |

Read these honestly. The synthetic world is simpler than a real fab, so Dana alone already scores high.
The generic column is a scripted stand-in, not an LLM. ACM's process model is deliberately different
from the ground truth, which is why it misses 5% of consequence predictions. The value of the PoC is the
method: a reproducible test set, a hidden ground truth, and scores anyone can recompute (`./start.sh test`,
or the Evaluation page).

### Where things are defined

| What | File |
|---|---|
| Plant physics, economics (8 h shift, 25 wafers/h, $750 per scrapped wafer, $150 lost margin per wafer), incidents | `backend/app/fab.py` |
| Seed expert knowledge: ontology, 9 rules, 8 actions, 3 constraints, consequence models, process model, criteria | `backend/knowledge/seed.json` (live copy: `backend/data/knowledge.json`) |
| Dana program + bridge (batch runs through `DanaSandbox`) | `backend/dana/digital_engineer.na`, `backend/dana/run_dana.py`, `backend/app/diagnosis.py` |
| ACM engine, approval hash, observation, learning | `backend/app/acm.py` |
| Job description, training loop, gates, golden data, RLHF update | `backend/app/knowledge.py` (job), `backend/app/training.py` |
| Evaluation and the generic stand-in | `backend/app/evaluation.py` |
| API (FastAPI) and UI (React + TypeScript + Vite) | `backend/app/main.py`, `frontend/src/` |

**Dana integration.** Dana 0.6.0.3.post3 is installed in its own venv (`./start.sh dana`). The app calls the
`.na` program in one subprocess per batch: about 5 s for 21 incidents. Without Dana, the same rules run
in a line-by-line Python mirror, and the header shows *○ Python mirror*. A test checks that both give
identical results.

### Limitations

- Synthetic data only; no MES/FDC/SECS-GEM connector.
- The interview extractor is a deterministic pattern parser, not an LLM. Sentences it can't structure are
  returned to the expert, never guessed.
- The Dana program is pure rules; it does not use Dana's `reason()` LLM calls yet.
- ACM's process model is set by the expert, not trained. XGBoost, OR-Tools, PostgreSQL/pgvector,
  Langfuse/Ragas and Docker Compose from the original plan are **not** in this PoC.
- Single user, no login; it listens on 127.0.0.1 by default.

### How it was built

The ACM-V2 approach (simulate on a copy, check rules, approve one exact plan, execute once, compare)
was re-implemented for a fab, with Dana as the reasoning layer. Python 3.12, FastAPI, React 18, Vite 5,
pytest (24 tests). Built with Claude Code.

### Business scale-up plan *(draft)*

1. One tool type (plasma etch) at one design-partner fab, read-only data.
2. A connector to the fab's FDC/MES, then a real expert interview and a shadow mode (predict, don't act) for 3 months.
3. A library of digital-engineer templates per tool family (etch, CVD, CMP, litho), sold per tool or per line.
4. Partnerships with industrial-AI platforms (such as Dana / SemiKong ecosystems) and system integrators.

## 5 · Benefits

| Benefit | Why it matters |
|---|---|
| **Consequence-aware decisions** | Every option comes with predicted yield, loss, downtime and risk, so the choice is economic, not a guess. |
| **Safety by construction** | Expert constraints block unsafe actions before approval (0 unsafe recommendations in the evaluation). |
| **Trust under bad data** | Missing data is shown as unknown and lowers confidence. Conflicts are resolved with expert rules. |
| **Expertise that stays** | Retiring experts' judgement becomes reviewable, versioned knowledge. |
| **Experts are paid, not replaced** | Human Incentives *(draft)*: the trainer earns 70% of the equivalent role's salary once their digital engineer is in full operation. |
| **Auditable** | Every conclusion cites a rule, every approval is bound to one plan hash, and every outcome is compared with the prediction. |
| **Gets better** | Validated outcomes recalibrate the consequence models. |

Business value *(placeholder figures, to be validated with a design partner)*: in the demo, the
recommended action saves about $16k of synthetic loss per incident against continuing. A real estimate
needs real scrap costs and incident frequencies.

## 6 · What next: from POC to MVP

| Stage | Scope |
|---|---|
| **Now: POC** (this repo) | Synthetic fab, Knowledge Capture Studio, Data Readiness, Dana `.na` diagnosis, ACM simulation, constraint checks, approval gate, execute once, predicted vs actual, learning, reproducible evaluation |
| **Next: MVP** | LLM-assisted interview extraction (still expert-approved), Dana `reason()` for explanations, a real LLM baseline in the evaluation, XGBoost consequence model trained on outcomes, OR-Tools for multi-tool scheduling, PostgreSQL + audit log, login and roles, Docker Compose |
| **Later** | Live FDC/MES connector in shadow mode, multi-tool and multi-line, a template library per tool family, a design-partner pilot with measured scrap reduction |

**Build it with us.** Looking for: a fab or equipment design partner, a process engineer (etch/CVD), an ML
engineer (process modelling), and a full-stack engineer. Contact: DzoanNguyentran@gmail.com.

## Quickstart

Requirements: Linux or WSL, Python 3.12, Node 18+, `curl`, `ss`; `uv` recommended (needed for `./start.sh dana`).

```bash
git clone https://github.com/Sherlock2019/Human-X-AI.git && cd Human-X-AI
./start.sh            # installs, builds the UI, serves http://127.0.0.1:9350
./start.sh dana       # optional: install the Dana runtime (a few minutes), then ./start.sh restart
./start.sh test       # 20 backend tests
./start.sh studio     # Aitomatic's own Dana Agent Studio on http://127.0.0.1:9360 (studio-stop to stop)
./start.sh stop
```

**Online demo (EC2, zero-downtime A/B deploy):** https://humanxai.100-31-100-157.sslip.io
`bash deploy/ec2-deploy.sh` builds the UI, ships the committed code, starts it in the idle slot (9350/9351),
health-checks it and only then switches nginx; the previous slot keeps running.
`bash deploy/ec2-deploy.sh rollback` switches back instantly; `status` shows both slots. The demo's data on
the EC2 (knowledge, golden data, model settings) is backed up before every release. No login: it is a demo.

Dana itself: `~/.cache/humanxai-dana/bin/dana --version` prints `Dana 0.6.0.3.post3`. Running
`dana backend/dana/digital_engineer.na` executes the program. The plain `pip install dana` from the
Dana docs also works in principle, but here pip spent more than 15 minutes resolving dependencies, so
`./start.sh dana` uses `uv`.

First things to try: click the three questions at the bottom of the Simulation page. Then approve and
execute the recommended action. Then open the Studio, fill in the sample interview, approve the 3 °C
constraint and the recalibration consequence model, and reload the Simulation page.

Options: `HX_PORT=9400 ./start.sh` · `HX_HOST=0.0.0.0` exposes it (**no login**).

---

© 2026 Dzoan Nguyen Tran · Made with love by DzoanNguyentran@gmail.com · A better World Builder.
All rights reserved. "Dana", "Aitomatic" and "SemiKong" are names of their respective owners and are used here only to
describe compatibility.
