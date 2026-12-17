# Demo walkthrough

1. Create a virtual environment and install development dependencies.
2. Run `wbops demo`.
3. Start the dashboard with `streamlit run app.py`.
4. Review the KPI cards and daily net sales curve.
5. Open **Сверка складского остатка**. The synthetic dataset contains one controlled discrepancy for SKU `WB-1003` at warehouse `Казань`.
6. Run `wbops reconcile` to inspect the full result in JSON.
7. Run `wbops risks` to review estimated days of stock cover.

To inspect CSV ingestion instead, run:

```bash
wbops ingest --directory examples/sample_csv
wbops reconcile
```

The sample CSV bundle is internally consistent and should reconcile to zero difference. Its movement completeness flag is explicitly set for this small teaching example.
