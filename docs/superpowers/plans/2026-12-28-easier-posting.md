# Easier posting: form before sign-in, goods presets, simple dates

Status: **built on 28 December 2026 and committed on the release branch. Not released.** "What happens today" describes the form before this work.

Scope: the customer's "Post a transport requirement" form. No change to the connection fee, PAN review, terms, bidding rules, API or database. No redesign; existing colours, icons and components stay.

## What happens today

| # | Finding | Where |
|---|---|---|
| 1 | A signed-out visitor who taps "Post a transport requirement" sees a sign-in box and no form. | `DemandComposer.tsx`, `if(!user)` |
| 2 | Signing in rebuilds this screen, so showing the form early is not enough: anything typed would be lost. | `main.tsx`, `DemandWorkspace key={user?.id...}` |
| 3 | The customer must type three separate date-times. | `DemandComposer.tsx`, step 1 |
| 4 | Goods category is an empty text box with no suggestions. | `DemandComposer.tsx`, step 2 |
| 5 | The server requires weight, length, width and height. It uses them to refuse bids from trucks that are too small. | `schemas.py`, `CargoCreate`; `demand_marketplace.py`, `cargo_fit_problem` |
| 6 | Pickup must be at least 30 minutes away, with start before end and end no later than the deadline. | `schemas.py`, `SCHEDULE_MIN_LEAD_MINUTES` |

## Part 1: Fill in the form before signing in

- Signed-out visitors get the same three steps. Address search, map pins and stops work as they do for customers.
- A short note at the top says: "Fill this in first. You need an account and a one-time PAN check before truck owners can see it." The PAN check must not come as a surprise at the end.
- "Save draft" and the last button open sign-in. The last button reads **"Sign in to continue"**, never "Publish", for a signed-out visitor. The sign-in box says "Sign in or create an account to save your load."
- After sign-in as a customer, the entries are saved **once** as an account draft and the form reopens on the same step with "Your load is saved as a draft." Nothing is published automatically. The customer still ticks the review box and presses Publish, and the server still checks contact details, PAN and terms.

### Keeping the entries safe

- Entries are kept in this browser tab only (`sessionStorage`), so they survive a refresh and sign-in, and go when the tab is closed.
- They contain addresses, so they are never put in the page address, logs or `localStorage`.
- They are deleted once the account draft is saved, when a customer signs out (in any tab), and through a "Clear form" button. Entries older than 24 hours are ignored and deleted.
- Stored data is untrusted when read back: only known fields of the expected type are used, with a size limit below the server's 30,000-character draft limit. Broken data gives an empty form, not an error.
- If saving the draft fails, the entries stay and the customer can retry. React development mode runs effects twice, so a guard must stop a double save.
- Signing in with a truck owner, driver or admin account shows the existing "Customer account required" message. The entries stay in the tab for a customer sign-in or "Clear form".
- Editing a published requirement or resuming a saved draft never reads or replaces these entries.

## Part 2: Goods presets

Large buttons above the goods fields:

| Preset | Fills category | Fills packaging | Size is asked |
|---|---|---|---|
| Household goods | Household goods | none | whole load |
| Furniture | Furniture | none | whole load |
| Cartons | Packed cartons | Cartons | one carton, and how many |
| Pallets | Palletised goods | Pallets | one pallet, and how many |
| Machinery or parts | Machinery or parts | none | whole load |
| Building material | Building material | none | whole load |
| Bagged goods | Bagged goods | Other | whole load |
| Something else | typed by the customer | none | whole load |

- Each preset also changes the example text under "Describe the goods", for example "2 beds, 1 fridge, 12 boxes; second floor, no lift".
- **Presets never fill in weight or size.** A guessed size would block suitable trucks or let in ones that are too small, and the form already promises that estimates are not silently filled in.
- Changing preset replaces category, packaging and the size question only. The description, weight and sizes stay. Moving between "whole load" and "one carton" shows a reminder to check the sizes.
- The size question reads "Size of one carton" or "Size of the whole load" instead of the current tick box. The tick box stays under "Handling and optional details".
- Presets are only ordinary text in the existing category field. Old drafts and requirements open under "Something else" with their text kept.
- Hazardous and temperature-controlled goods stay unavailable. The server's checks are unchanged.

## Part 3: Simple dates

Three questions replace the three date-time boxes:

1. **Pickup day:** Today, Tomorrow, or Pick a date.
2. **Pickup time:** Morning (6 am–12 pm), Afternoon (12–5 pm), Evening (5–9 pm), or Any time (6 am–9 pm).
3. **Deliver by:** Same day, Next day, Within 3 days, or Pick a date. The deadline is 9 pm on that day; Same day with an evening pickup uses 11 pm.

- Under the answers, a plain sentence shows the result: "Pickup Tue 29 Dec, 6 am–12 pm. Deliver by Wed 30 Dec, 9 pm."
- **"Set exact times"** opens today's three boxes, already filled in. Anything typed there wins.
- Nothing is chosen in advance, so nobody publishes a date they didn't pick.
- For Today, the start moves to at least 60 minutes from now, rounded up to the half hour. This leaves a margin over the server's 30-minute minimum. A time slot with under an hour left is disabled, with the reason shown.
- For Today: "Truck owners have little time to bid." If PAN is not verified, also: "PAN is checked by a person, so today's pickup may not be possible."
- If a draft's pickup time has passed, the form asks for a new day on opening and again before Publish.
- The form still stores the same `start`, `end` and `deadline` values, so drafts, "Repeat as drafts", editing and the API need no change. An existing date that doesn't match a preset opens in "Set exact times".

## Files

- New: `src/lib/guest-requirement.ts` (keep, read, clear), `src/lib/goods-presets.ts`, `src/lib/pickup-times.ts`, `src/components/GoodsPresets.tsx`, `src/components/PickupTimes.tsx`, with a test beside each.
- Changed: `DemandComposer.tsx`, `DemandWorkspace.tsx`, `PublishReadiness.tsx`, `main.tsx` (sign-in message, clearing on sign-out), `DemandMarketplace.css`.
- Browser tests to update for the new fields: `e2e/demand-marketplace.spec.ts`, `e2e/release-demand-maps.spec.ts`. The first already looks for old address labels ("Pickup address — private"), so check how it runs before changing anything.
- No backend, migration, environment or dependency change.

## Tests, written first

- **Entries:** survive refresh and sign-in; saved to the account once; kept when saving fails; cleared after saving, on sign-out, by "Clear form" and after 24 hours; broken, oversized and unknown data ignored; never sent for a non-customer; never mixed into an edit or a resumed draft.
- **Signed out:** all three steps can be completed; no publish or draft request is sent; the PAN note is shown; the last button never says Publish.
- **Still enforced:** an unverified customer cannot publish after signing in. The existing server tests cover this and must still pass.
- **Presets:** right fields filled; weight and sizes never touched; typed text kept; old categories open correctly; no preset uses a restricted category.
- **Dates:** each choice gives valid start, end and deadline; late evening, month end and year end; slot disabled near its end; passed dates caught; exact times open and win.
- **Browser, 390 px and desktop:** full journey from signed-out form to saved draft to publish with fictional data; keyboard only; labels, focus and visible selected state; buttons at least 44 px.
- Then the full website tests, build, backend unit tests and `git diff --check`.

## Build order

1. Simple dates.
2. Goods presets.
3. Form before sign-in, last because it carries the most risk.
4. Browser tests and a check on a phone-sized screen.

Each step works on its own and could be released separately. Release is website only; rolling back is redeploying the previous website. Drafts stay compatible both ways.

## Risks

- **Google Maps use may rise**, because visitors can search addresses in this form before signing in. The public price estimate page already allows this. Before release, check the daily limit and billing alert in Google Cloud (owner's account).
- **More unfinished drafts.** Drafts are private and truck owners never see them.
- **PAN is still the biggest stop.** This plan makes it visible earlier but doesn't remove it.

## How we will know it worked

Compare the two weeks before and after release: new customer accounts, accounts with at least one draft, and published requirements. Leave out TEST records. No new visitor tracking is added. With few customers these numbers will be small, so also watch 3–5 real people use the form.

## Owner decisions

1. **Preset list:** are these eight right for your customers?
2. **Pickup times:** do 6 am–12 pm, 12–5 pm and 5–9 pm match how your truck owners work?

Both are easy to change later, so building can start with the values above.

## Left out on purpose

Guessed sizes or an "I don't know the size" option, changing when PAN is checked, showing a price estimate in the form, saved addresses, Hindi, and any fee change.
