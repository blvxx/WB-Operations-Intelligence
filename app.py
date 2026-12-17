"""Streamlit dashboard for WB Operations Intelligence."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from wbops.analytics import get_daily_sales, get_reconciliation, get_stock_risks
from wbops.db import DEFAULT_DB_PATH, get_summary, init_db
from wbops.staging import get_staging_summary

st.set_page_config(page_title="WB Operations Intelligence", page_icon="📦", layout="wide")
init_db()

st.title("WB Operations Intelligence")
st.caption("Локальная операционная аналитика · Demo mode / CSV import")

summary = get_summary()
staging_summary = get_staging_summary()
if staging_summary["page_count"]:
    with st.expander("Raw Wildberries API staging · not yet normalized"):
        s1, s2, s3 = st.columns(3)
        s1.metric("Staged pages", staging_summary["page_count"])
        s2.metric("Raw records", staging_summary["record_count"])
        s3.metric("Last fetched", staging_summary["last_fetched_at"] or "—")
        if staging_summary["by_source"]:
            st.dataframe(staging_summary["by_source"], use_container_width=True, hide_index=True)
        st.caption(
            "These are preserved provider payloads. They are not yet mapped into "
            "canonical sales, orders or physical stock facts."
        )

if summary["snapshot_date"] is None:
    st.warning("Данные ещё не загружены. Выполните wbops demo или импортируйте CSV-набор.")
    st.code("wbops demo\nstreamlit run app.py", language="bash")
    st.stop()

source_label = summary["source_label"]
source_kind = summary["source_kind"]
if source_kind == "synthetic_demo":
    st.info(f"DEMO MODE · {source_label}. Все значения синтетические и не относятся к реальному кабинету продавца.")
else:
    st.caption(f"Источник: {source_label} · Последняя загрузка: {summary['loaded_at'] or 'не указана'}")

st.caption(
    f"База данных: {DEFAULT_DB_PATH} · Снимок остатков: {summary['snapshot_date']} · "
    f"Складов: {summary['warehouse_count']}"
)

kpi1, kpi2, kpi3, kpi4 = st.columns(4)
kpi1.metric("Нетто-продажи", f"{summary['net_sales']:,.0f} ₽".replace(",", " "))
kpi2.metric("Продано, шт.", f"{summary['sold_units']:,}".replace(",", " "))
kpi3.metric("Заказы в обработке", summary["open_orders"])
kpi4.metric("Доступный остаток", f"{summary['available_stock']:,}".replace(",", " "))

st.divider()
left, right = st.columns([1.5, 1])
with left:
    st.subheader("Динамика нетто-продаж")
    daily = get_daily_sales()
    if daily:
        chart = pd.DataFrame(daily).set_index("date")
        st.line_chart(chart, y="net_sales", y_label="Продажи, ₽")
    else:
        st.info("Нет записей о продажах.")
with right:
    st.subheader("Сводка")
    st.write(f"Оборот до возвратов: **{summary['gross_sales']:,.0f} ₽**".replace(",", " "))
    st.write(f"Возвраты: **{summary['returns_amount']:,.0f} ₽**".replace(",", " "))
    st.write(f"Количество заказов: **{summary['orders_count']}**")
    st.write(f"Отменённые заказы: **{summary['cancelled_orders']}**")
    st.write(f"SKU: **{summary['sku_count']}**")

st.divider()
st.subheader("Сверка складского остатка")
reconciliation = get_reconciliation()
if reconciliation["status"] == "not_verifiable":
    st.warning(reconciliation["reason"])
else:
    discrepancies = [
        row for row in reconciliation["rows"] if row.get("status") == "discrepancy"
    ]
    unverifiable = [
        row for row in reconciliation["rows"] if row.get("status") == "not_verifiable"
    ]
    balanced = [row for row in reconciliation["rows"] if row.get("status") == "balanced"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Проверено пар SKU / склад", len(reconciliation["rows"]))
    c2.metric("Сходится", len(balanced))
    c3.metric("Расхождения", len(discrepancies))
    c4.metric("Нельзя проверить", len(unverifiable))
    st.caption(
        f"Период: {reconciliation['opening_date']} — {reconciliation['closing_date']}. "
        "Расчёт: начальный остаток + поступления + возвраты + перемещения − продажи − списания."
    )
    if discrepancies:
        st.error("Найдены расхождения. Они требуют проверки первичных документов и полноты движений.")
        st.dataframe(discrepancies, use_container_width=True, hide_index=True)
    elif unverifiable:
        st.warning(
            "В проверяемых парах расхождений не найдено, но полная сверка невозможна: "
            "есть SKU / склады без сопоставимых снимков."
        )
    else:
        st.success("Все проверяемые пары SKU / склад совпали.")
    if unverifiable:
        st.dataframe(unverifiable, use_container_width=True, hide_index=True)

st.divider()
st.subheader("Риски нехватки товара")
risks = get_stock_risks()
at_risk = [row for row in risks if row["risk_level"] != "ok"]
if at_risk:
    st.dataframe(at_risk, use_container_width=True, hide_index=True)
else:
    st.success("По текущей эвристике критичных остатков нет.")
with st.expander("Все SKU и склады"):
    st.dataframe(risks, use_container_width=True, hide_index=True)

st.caption(
    "Покрытие остатка рассчитывается по продажам за последние 14 дней. Порог 7 дней — "
    "сигнал для проверки, а не автоматическое решение о закупке."
)
