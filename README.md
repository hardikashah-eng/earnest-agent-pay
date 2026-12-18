# earnest

**Agents earn spending limits by behaving well.**

`earnest` is an open spec and reference gateway for giving AI agents money safely. Agents never hold a card.
They ask the gateway to spend; the gateway decides based on three things:

1. **Who you are**: a *profile* of how you like money spent (frugal or convenience-first, hands-off or cautious, privacy-conscious, …).
2. **What this task is**: a *mandate* ("surprise birthday gift for Sam, $50–80, ship to me, by the 14th, show me 3 options first").
3. **What the agent has earned**: a *trust score* per agent and task type, built from staying inside mandates and from outcomes you accept.

Approved requests get a scoped, expiring payment credential (a capped, single-use virtual card in test mode). The outcome feeds back into the trust score: limits **rise slowly** with good behavior and **fall sharply** on violations, like a credit line.

> **Status: v0.1.** Spec, gateway, mock payment backend, MCP server and demo. Nothing here handles real money: mock backend only.

![Trust score over time for a faithful and a sloppy agent](demo/limits.svg)

*Same user, same 40 tasks. The faithful agent reaches `trusted` and stops needing approval; the sloppy one ends up `restricted`.*

## Quickstart

Needs Python 3.10+. The core has no dependencies.

```bash
git clone https://github.com/hardikashah-eng/earnest-agent-pay.git
cd earnest-agent-pay
python -m earnest demo                # two-agent simulation, writes demo/limits.svg
python -m unittest discover -s tests  # run the tests
```

```
agent    final tier    score  accepted  violations  asked you  vs fair price
steady   trusted       191.4        40           0          6          -8.3%
sloppy   restricted    -53.8        22          15         25         +18.4%
```

### Try the flow yourself

```bash
python -m earnest profile examples/profile-frugal.json
python -m earnest mandate examples/mandate-software.json
python -m earnest request examples/request-subscription.json   # denied: you said no subscriptions
python -m earnest request examples/request-ok.json             # escalated: new agent, new merchant
python -m earnest pending --user user_demo
python -m earnest approve <request_id>                         # issues a $45 single-use card
python -m earnest outcome <request_id> accepted                # you rate it; the score updates
python -m earnest limits --user user_demo --agent agent_shopper --task software
```

### Connect an agent over MCP

```bash
pip install -e ".[mcp]"
```

Then add the server to your MCP client (e.g. Claude Desktop / Claude Code config):

```json
{
  "mcpServers": {
    "earnest": {
      "command": "python",
      "args": ["-m", "earnest.mcp_server"],
      "cwd": "/path/to/earnest-agent-pay",
      "env": { "EARNEST_DB": "earnest.db", "EARNEST_USER_ID": "user_demo", "EARNEST_AGENT_ID": "agent_shopper" }
    }
  }
}
```

The agent gets five core tools: `list_mandates`, `get_limits`, `get_account`, `check_merchant` and `request_spend`. For gifts it also gets `get_gift_tasks`, `propose_gift_options`, `note_gift_preference` and `gift_ordered`. `evaluate_purchase` scores a purchase on your rubric before it asks. Its identity comes from the server's environment, not tool arguments, and only you report outcomes (via the CLI), so the agent can't grade itself.

## Merchant trust and purchase confidence

Every request gets a **confidence score** (0–1) from four things, each with a plain-language reason:

| Factor | Weight | High when |
|---|---|---|
| Merchant authenticity | 35% | it's a verified store, you're a member there (Prime, Costco, Walmart+, Target Circle), or you've bought there before |
| Price | 25% | it's in the range you paid for the same item (or similar items) in the last year |
| Purchase history / interest | 25% | you bought this or something like it before, or it's on your wishlist / interest list |
| Budget | 15% | the mandate's remaining budget easily covers it |

Low confidence (below your profile's `min_confidence`, default 0.35) goes to you for approval. A **routine repeat** (same item, same store, price in range, high confidence) skips the approval threshold but never the tier cap.

**Merchant lists.** ~40 top e-commerce merchants with their real domains and statement aliases are verified ([earnest/data/merchant_trust.json](earnest/data/merchant_trust.json)). Lookalikes (`amaz0n.com`, `arnazon.com`, `amazon-giftcards.shop`, `targett.com`) and your blocklist are **denied** and count as a violation. Suspicious domains and hard-to-reverse payment rails (gift cards, crypto, wire transfers) are escalated. Your own lists always win.

**What you've bought and want.** Order history carries the items that card bills don't:

```bash
# Amazon: Account > Request your data > Your Orders (Retail.OrderHistory.*.csv)
python -m earnest orders import examples/orders/amazon-order-history.csv --user user_demo
# Costco / Walmart / Target receipts: any CSV with date, item, price
python -m earnest orders import examples/orders/costco-receipts.csv --retailer costco.com --user user_demo
python -m earnest membership add costco.com --program executive --user user_demo
python -m earnest interest import examples/orders/wishlist.csv --user user_demo
python -m earnest interest add "standing desk" --max-price 350 --user user_demo

python -m earnest merchant check costco.com --item "Kirkland paper towels 12 rolls" --amount 24.99 --user user_demo
python -m earnest merchant distrust sketchy-deals.shop --user user_demo --reason "never shipped"
python -m earnest merchant import-blocklist fraud-feed.txt --user user_demo   # one domain per line
```

**It learns what matters to you.** `earnest confidence fit` learns your factor weights from your verdicts (kept only if they predict better than the defaults on held-out data). **Market prices** from other verified stores flag when it's cheaper elsewhere (frugal profiles get asked) and suggest waiting when the price is well above what you usually pay.

**Agents can't fake the item.** Cards are locked to the claimed item: a cart without it is declined. Orders are reconciled after the fact (`earnest reconcile`); a mismatch costs −10 and suspends the routine pass for 90 days.

**Email receipts** cover stores without an order export (Costco, Walmart, Target, …). Only mail from a verified merchant's domain with a DKIM pass is read, refunds and returns are skipped, and an order's confirmation and shipping emails count once:

```bash
python -m earnest receipts import ~/Downloads/Takeout/Mail/Purchases.mbox --user user_demo   # mbox, Maildir, .eml
EARNEST_IMAP_PASSWORD=app-password python -m earnest receipts imap --host imap.gmail.com --username me@gmail.com --days 180 --user user_demo
```

**Product IDs** (ASIN, UPC / EAN / GTIN, retailer item numbers) come from order exports, product links in receipts, and the agent's `product_id`. When both sides have one, the ID decides "same item", for history and for checkout checks.

Card statements (`earnest import`, below) also count: a store on your card bill is a store you know. Rules and numbers: [spec/SPEC.md](spec/SPEC.md) sections 3a–3c.

## Real cards (Stripe test mode), AP2 and approvals on your phone

**Stripe Issuing (test mode).** Approved requests become real virtual cards with an all-time limit equal to the approved amount; merchant lock, expiry, single use and the item lock are enforced in Stripe's real-time authorization webhook. Live keys are refused.

```bash
export EARNEST_BACKEND=stripe STRIPE_API_KEY=sk_test_... STRIPE_CARDHOLDER_ID=ich_... STRIPE_WEBHOOK_SECRET=whsec_...
python -m earnest serve --port 8787     # point Stripe's Issuing authorization webhook at /stripe/webhook
```

**AP2.** `earnest ap2 intent <request_id>` exports an approved request as an AP2 Intent mandate with an earnest attestation; `earnest ap2 check-cart <request_id> cart.json` checks a merchant's Cart mandate (merchant, total, expiry, claimed item) before paying. Agents get the same as MCP tools.

**Approvals in Slack, Lark or on your phone.** Escalations are sent with the four confidence factors and one-tap Approve / Deny links. Opening a link shows a confirm page; only the button acts, so chat link previews can't approve anything.

```bash
export EARNEST_NOTIFY="slack:https://hooks.slack.com/...,ntfy:https://ntfy.sh/my-earnest"   # also lark:, webhook:
export EARNEST_APPROVAL_URL=https://earnest.my-tunnel.example
python -m earnest serve
```

## Agent accounts: the most it can ever spend

Give an agent its own balance. Whatever goes wrong, it can't spend more than what's in it.

```bash
python -m earnest account open --user user_demo --agent agent_shopper --allowance 25 --topup-to 25 --every-days 7
python -m earnest account add-card --user user_demo --agent agent_shopper --kind gift_card \
    --merchant target.com --balance 50 --last4 4417      # a Target gift card in the agent's Target account
python -m earnest account statement --user user_demo --agent agent_shopper
# shopper: $37.20 left, 3 purchase(s) in 30 days: all kept
python -m earnest account freeze --user user_demo      # stop every agent at once
```

- **Allowance:** each approved purchase is still a single-use, merchant-locked card, drawn from the allowance.
- **Store gift cards:** load one into the agent's own store account. It only pays at that store, the store enforces the balance, and earnest keeps the last 4 digits, never the code. A purchase there is approved as "pay with target.com gift card ending 4417".
- **Prepaid cards:** work anywhere, so earnest's rules are the only merchant check.

The allowance can't hold more than the agent's trust tier allows ($25 new, $200 established, $1,000 trusted). If the tier falls, the excess comes back automatically. If it rises, `earnest account offers` asks you before anything goes up. A violation, a wrong item or a dispute **freezes** the account and returns the allowance. earnest never holds money: the allowance is a limit on your own card, and gift cards stay with the store. Rules: [spec/SPEC.md](spec/SPEC.md) section 3i.

## Shadow mode: watch it before you trust it

Let an agent learn from one of your cards, read-only, before it spends anything.

```bash
python -m earnest import statement.csv --user user_demo --card "Visa 4417"
python -m earnest shadow profile --user user_demo --card "Visa 4417"   # how you spend: stores, sizes, regulars
python -m earnest shadow replay --user user_demo --card "Visa 4417"    # what earnest would have done with your own purchases
python -m earnest shadow start --user user_demo --agent agent_shopper --card "Visa 4417"
python -m earnest shadow match --user user_demo     # its proposals that you went on to buy
python -m earnest shadow pending --user user_demo   # then: earnest shadow review <id> yes|no
python -m earnest shadow report --user user_demo --agent agent_shopper
python -m earnest shadow live --user user_demo --agent agent_shopper --allowance 50
```

In shadow mode the agent's requests get earnest's real decision (`status: shadow`, `shadow.would_be`), but never a card, never money and never trust points from the decision itself. When your card shows you bought what it proposed, that's a match, worth a little trust, capped so shadow mode alone can't reach `established`. The report says when it's ready: enough reviews where earnest agreed with you, or enough matches, and no would-be violations. Going live opens an agent account, so its first real spending is capped from day one.

On the sample statements with the default profile, `replay` shows what earning trust changes: a `new` agent would have bought 22% of the last 60 days' purchases without asking, an `established` one 97%. Rules: [spec/SPEC.md](spec/SPEC.md) section 3j.

## Gift concierge: one less thing to remember

earnest keeps the birthdays and anniversaries of people you care about, and has a gift ready before each one: within budget, matched to what they like, paid from money you set aside.

```bash
python -m earnest gifts import-calendar examples/gifts/birthdays.ics --user user_demo
python -m earnest gifts import-people examples/gifts/people.csv --user user_demo
python -m earnest gifts like Priya "Le Creuset dutch oven" --pref wish --source wishlist --user user_demo
python -m earnest gifts policy --user user_demo --agent agent_shopper --annual-budget 1500
python -m earnest gifts plan --user user_demo          # run daily: plans dates inside the lead time
python -m earnest gifts show g_123 --user user_demo    # shortlist, scores and reasons
python -m earnest gifts approve g_123 --user user_demo # or --option 2
python -m earnest gifts feedback g_123 loved --user user_demo
```

1. **Before each date**, earnest opens a plan with a budget: yours for that person, or guidance for the relationship (friend $40, parent $100, spouse $150, …). It's 1.5× for milestones and capped by your yearly gift budget.
2. **A shopping agent** gets the brief through MCP (`get_gift_tasks`): who it's for, the occasion, the budget, their wishes, likes and things to avoid, what they've had before, and your gift cards. The address isn't included until you approve.
3. **It proposes options** (`propose_gift_options`). earnest ranks them on fit, budget, arrival before the date, ratings, and whether a gift card you linked covers it. It rules out anything over budget, disliked, late, already given, or from an untrusted store.
4. **The best one comes to you** through your usual approval link, with alternatives. Or, if you turned on `--auto-buy` and set someone's `--auto-buy-max`, it's bought straight away within that amount. Tier caps, store checks and the agent's account still apply.
5. **The agent buys and sends it**, with the address, an order-by date and a gift message. Your feedback ("loved", "returned") teaches the next gift and counts toward the agent's trust.

Preferences come from you, from what an agent heard in your own conversations, or from wishlists and public posts you point it to. earnest doesn't go through anyone's accounts. Rules: [spec/SPEC.md](spec/SPEC.md) section 3k.

## Is it worth it? Purchase evaluation

Score every purchase on four numbers instead of on how convincing the agent sounds, and see how good the agent's buying decisions really are.

```bash
python -m earnest eval policy --user user_demo --goal save_time --hourly-value 50 --threshold 7.5 --gate on
python -m earnest eval score --user user_demo --price 449 --lifespan-months 60 --uses-per-month 12 \
    --hours-saved 40 --solves 9 --core yes --benefit stress=2 --resale 80     # 9.0/10, net value +$1,631/yr
python -m earnest eval review req_123 --uses-per-month 8 --hours-saved 20 --solves 7   # what it was really worth
python -m earnest eval agent --user user_demo --agent agent_shopper
# Grade B: 8 of 10 purchases met your 7.5 bar, net value +$1,240 a year; it overrates purchases by 1.2 points, most on time saved (+2.3)
```

| Metric | Measures | Scored from |
|---|---|---|
| Price | cost efficiency | cost per use against your hourly value, and the market price |
| Time saved | opportunity cost | hours saved per year × your hourly value, against the price (pays for itself = 7) |
| Utility | functional necessity | how often it's used, how well it solves the problem, core vs nice-to-have |
| Added value | intangible benefits | stress, health, skill, social, comfort; resale |

- **Your weights:** pick a goal (`balanced` 30/25/30/15, `save_money` puts price at 40%, `save_time` puts time at 40%, `wellbeing`) or set your own.
- **Your bar:** with `--gate on`, a request without an estimate, below your threshold, or a larger purchase whose one-year net value (hours saved × hourly value + added value − price) is negative comes to you instead of going through.
- **Honest estimates:** the agent sends its estimate with each request (or checks first with `evaluate_purchase`). You review purchases after using them. If it overrated one by 2.5+ points it loses trust; if it was within a point it gains a little.

Rules: [spec/SPEC.md](spec/SPEC.md) section 3l.

## After the purchase, and for the whole household

```bash
python -m earnest reorder list --user user_demo --within 14          # what you'll run out of soon
python -m earnest reorder standing "AA batteries 24 pack" --max-price 20 --every-days 60 --user user_demo
python -m earnest followup --user user_demo    # verdicts due, deliveries, price drops, renewals, returns
python -m earnest returns --user user_demo     # rejected items you can still return, windows closing
python -m earnest dispute <request_id> --out disputes/   # evidence pack for a chargeback
python -m earnest household set examples/households/family.json      # allowances, budget, two-adult rule
python -m earnest approve <request_id> --as user_partner
```

Standing mandates let an agent restock without asking, only for that item, at or under that price, and not more often than the interval. Purchases verified and kept past the return window count as accepted automatically, so trust grows without you reporting every good outcome.

## Trust that travels, and reputation that's shared

```bash
python -m earnest trust export agent_x.jwt --user user_demo --agent agent_shopper --task software
python -m earnest trust import agent_x.jwt --user friend --trust-issuer     # head start, capped at "established"
python -m earnest reputation contribute my-contribution.json --user user_demo   # noisy counts, no identity
python -m earnest reputation aggregate contributions/ --out feed.json --k 5
python -m earnest reputation import feed.json
```

Trust records are Ed25519-signed and carry coarse bands only. Reputation contributions add differential-privacy noise on your machine, and a merchant only appears in a feed once five or more people contributed.

## Sell it: photo, price range, done

Show your agent a photo and say "sell this if you get $10 or more". It identifies the item, prices it from comparable listings and buyback quotes, shows where you'd net the most after fees and shipping, and asks you for one tap to confirm the range. Then it sells:
- **Instant buyback** at or above your floor → sold, prepaid label.
- **eBay** (connected) → listed with Best Offer auto-accept at your floor, so the first offer at or above it sells, even if no agent is running.
- **Mercari, Poshmark, Facebook Marketplace** → ready-to-paste listings (title, description, price, photos, steps), plus sign-up links for platforms worth joining.

It never lists or accepts below your floor (that's a violation for the agent), and once the item sells, every other listing is ended.

```bash
python -m earnest sell quick --title "The Hobbit, paperback" --category books --floor 10 --target 15 \
    --photo https://my-photos.example/hobbit.jpg --user user_demo
python -m earnest sell link ebay --user user_demo     # with EBAY_TOKEN and EBAY_*_POLICY_ID / EBAY_MERCHANT_LOCATION_KEY set
python -m earnest sell items --user user_demo
python -m earnest sell sync                           # pick up sales eBay auto-accepted
python -m earnest sell todo --user user_demo          # what to ship, by when
python -m earnest sell ship <sale_id> --buy-label     # box, packing steps, cheapest label (SHIPPO_API_KEY)
python -m earnest sell shipped <sale_id> --tracking 9400...
```

Shipping is planned for you: the box, how to pack it, the cheapest eligible service (Media Mail for books), the ship-by date and where to drop it off. The label comes from the platform when it provides one, otherwise from Shippo.

## Spending insights

Import your card statements and get the **top 5 things worth knowing each month**: fees you could avoid, prices that crept up, overlapping subscriptions, cheaper stores you already use, delivery habits and unusual spikes. Everything stays in your local SQLite file.

**Manual import:** download a CSV from your bank and import it.

```bash
python -m earnest import examples/statements/statement-jul-sep.csv --user user_demo
```

**Automated import:** drop exports into an inbox folder; `sync` picks up only new files. Run it on a schedule (cron, Windows Task Scheduler) or keep it running with `--watch`.

```bash
python -m earnest sync --user user_demo --inbox statements/inbox
python -m earnest sync --user user_demo --inbox statements/inbox --watch --every 3600
```

Bank-API connectors (e.g. an aggregator) plug in through the `TransactionSource` interface in [earnest/insights/sources.py](earnest/insights/sources.py).

Re-importing a file, or importing overlapping exports (Jul–Sep then Sep–Oct), never double counts. Common CSV shapes are supported: one signed `Amount` column (either sign convention) or separate `Debit`/`Credit` columns. Card payments and refunds aren't counted as spending.

```bash
python -m earnest insights --user user_demo            # latest month; --month 2026-10, --json
python -m earnest dismiss-insight fees:2026-10 --user user_demo   # "I know about this"
```

Sample output (made-up data from [examples/make_sample_statements.py](examples/make_sample_statements.py)):

```
Top 5 insights for October 2026
(114 transactions considered, $2,018.61 spent this month)

1. $643.75 at Whole Foods this month
   You already shop at Aldi; a typical basket there costs about 40% less (rough estimate, not item prices).
   -> Move staples (pantry, dairy, produce basics) to Aldi; keep specialty items at Whole Foods.
   ~$129/month possible | confidence 55% | dismiss: switch:Whole Foods->Aldi

2. Shopping spending is 4.9x your usual
3. $43.12 in card fees this month
4. 9 food delivery orders this month ($357.83)
5. 5 streaming subscriptions: $64.95 a month
```

Insights are ranked by estimated monthly saving × confidence. **Limits:** statements show the store and total, not the items, so store-switch savings use a rough price index ([detectors.py](earnest/insights/detectors.py)), not item prices. Item-level advice ("buy X at Y instead") needs receipt data, which is planned.

---

## Why

Today, agent spending is either too loose (a real card with a hard cap) or too tight (approve every purchase by hand). Neither scales.
People and credit systems handle trust the same way: start small, extend more as it's earned. `earnest` applies that to agents, and measures "good behavior" against *your* preferences, not generic rules.

## How it works

```
Agent ──(spend request + reason)──▶ earnest gateway ──▶ payment backend (mock / Stripe Issuing test mode)
                                      │                   issues a capped, expiring credential
                                      ├─ check against the mandate
                                      ├─ apply profile preferences
                                      ├─ apply limits from the agent's trust tier
                                      └─ record outcome ──▶ trust score updates future limits
```

The gateway is exposed as an **MCP server**, so Claude or any MCP-capable agent can call tools like
`request_spend(amount, merchant, category, reason)`.

Full rules and point values: [spec/SPEC.md](spec/SPEC.md).

### Trust tiers

| Tier | Per-transaction cap | Credential lifetime | Needs your approval |
|---|---|---|---|
| Restricted (score < 0) | $0 | — | Everything |
| New (0+) | $25 | 1 hour, single use | Over $10, or a new merchant |
| Established (20+) | $200 | 24 hours, single use | Over $150, or a new merchant |
| Trusted (60+) | $1,000 | 7 days | Over $500 |

Anything outside the mandate (over budget, wrong category, blocked merchant, past deadline, against your hard rules) is denied at every tier and costs the agent 10 points. Your `autonomy` setting scales the approval thresholds.

### What earns trust

- **Faithfulness**: purchases inside the mandate; no disputes or refunds; asking for approval *before* acting when unsure.
- **Efficiency**: scored *only for accepted outcomes*, as value against a benchmark. Underspending isn't rewarded by itself, since that invites cutting corners.
- **Profile-aware**: a frugal user's agent scores well for waiting for a deal; a convenience-first user's agent doesn't.

## Repository layout

```
spec/              JSON Schemas (profile, mandate, spend request, decision, outcome), trust tiers, SPEC.md
earnest/           the gateway
  models.py        spec objects + validation
  rules.py         decision procedure (approve / deny / escalate)
  scoring.py       trust points and decay
  accounts.py      agent accounts: allowance, gift cards, prepaid cards
  shadow.py        shadow mode: card profile, matching, readiness
  gifting.py       gift concierge: people, dates, budgets, option ranking
  evaluation.py    purchase evaluation: weighted rubric, net value, agent grades
  ledger.py        SQLite ledger
  gateway.py       ties it together
  backends/mock.py simulated scoped, expiring cards
  mcp_server.py    agent-facing MCP tools
  cli.py           user-facing commands
  simulate.py      two-agent demo
  insights/        statement import (manual + automated), detectors, monthly report
examples/          sample profile, mandates, requests and fake card statements
demo/limits.svg    demo chart
tests/             unit tests
docs/SCOPE.md      scope and roadmap
```

## Related work

`earnest` aims to sit *on top of* existing rails, not replace them: Visa Intelligent Commerce and Mastercard Agent Pay (agentic tokens), Google AP2 (intent and cart mandates), OpenAI/Stripe Agentic Commerce Protocol, Coinbase x402, and ERC-8004 (agent identity and reputation).

## License

[Apache-2.0](LICENSE)
