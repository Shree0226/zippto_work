# 20-minute evaluator walkthrough — Zippto Night Owl

## 0:00–2:00 | Business problem
Zippto launched 00:00–04:00 delivery in four cities. Finance suspects night operations burn cash; Growth believes they create repeat behaviour. The analysis tests both the unit economics and the free-delivery experiment.

## 2:00–5:00 | Dataset and cleaning
The source contains 340,249 raw order rows, plus customer, store, rider, experiment and cost tables. We deduplicated by order_id (3,702 extra rows removed), removed 900 test orders after deduplication, standardised city aliases, converted 102,224 UTC-stamped rows to IST, and linked refund rows to parent orders. Only delivered orders enter delivered-order metrics; 316,981 remain.

## 5:00–9:00 | Twelve questions and SQL
Show the 12 Business Questions view. Explain that each question has a result, methodology and corresponding SQL. Point out that SQL and Python agreed in the original local execution recorded in the project workflow. For q06/q07, stress that fixed costs include all eligible store-nights, including nights with no orders.

## 9:00–13:00 | Unit economics
Night AOV is ₹475.08 versus ₹575.30 day. Night variable contribution is +₹45.87/order, but 16 night-enabled stores × 57 nights × ₹2,300 = ₹2,097,600 fixed store-night cost. Allocating this across 29,343 night orders produces fully loaded contribution of −₹25.62/order. Day contribution is +₹94.88/order. Hyderabad is worst per night order at −₹56.49; Gurugram is close at −₹55.24.

## 13:00–16:00 | Experiment
The free-delivery group has 0.7467 night orders per assigned user versus 0.6501 for control: +14.85%, bootstrap 95% CI 10.15%–19.67%. Welch p-value is approximately 1.66e-10. However, the treatment's variable contribution per order is ₹34.43 versus ₹59.13 for control because delivery fees are waived. Conversion p=0.377, so do not claim conversion improved significantly. More orders do not automatically mean more profit.

## 16:00–18:00 | Dashboard
Demonstrate navigation, city filter where applicable, KPI cards, hourly demand, city profitability, customer repeat rates, experiment weekly lift, data-quality audit and expandable SQL methodology.

## 18:00–20:00 | Recommendation
Do not scale blanket free delivery yet. Improve night density first: set minimum orders-per-store-night thresholds, consolidate weak city/store shifts, test targeted incentives and measure incremental contribution after delivery-fee loss. Keep day operations protected. Reassess city-level expansion after a controlled density intervention.

## Likely evaluator questions

1. **Why convert UTC to IST first?** The 00:00–04:00 definition and launch cutoff are local IST; classifying before conversion mislabels orders.
2. **Why remove duplicates by order_id?** The brief defines duplicate rows as repeated order IDs; keeping twins double-counts GMV and costs.
3. **Are refunds orders?** No. They are separate negative rows linked to the parent delivered order.
4. **Why exclude cancelled orders?** The business questions specify delivered orders.
5. **How is night defined?** 00:00 inclusive to 04:00 exclusive IST.
6. **How is gross margin applied?** 22% to GMV less discount plus linked refund amount; delivery fee is then added.
7. **Why include zero-order store-nights?** The store incurs the fixed night operating cost even if no orders arrive.
8. **Why is night variable CM positive but fully loaded CM negative?** ₹45.87 variable CM/order is outweighed by ₹71.49 fixed store-night allocation/order.
9. **What does 85.72% repeat rate mean?** Of customers with at least one night order, 85.72% placed at least two; it is not a causal launch effect.
10. **What is the experiment denominator?** Every assigned user, including those with zero night orders.
11. **Does +14.85% lift mean free delivery is profitable?** No. Fee waiver lowers contribution/order; incremental profit must be tested.
12. **Is conversion significantly higher?** No; the reported two-sided conversion p-value is 0.377.
13. **Which city is worst?** Hyderabad per night order (−₹56.49), narrowly worse than Gurugram (−₹55.24).
14. **What is the main recommendation?** Fix night density and city/store economics before scaling incentives.
15. **What are key limitations?** The experiment's causal validity depends on assignment integrity and absence of interference; descriptive repeat rates are selection-conditioned; fully loaded cost allocation is a management accounting allocation.
