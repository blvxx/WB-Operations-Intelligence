"""Streamlit dashboard for WB Operations Intelligence."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from wbops.analytics import get_daily_sales, get_reconciliation, get_stock_risks
from wbops.collection_audit import audit_collection_integrity
from wbops.db import DEFAULT_DB_PATH, get_summary, init_db
from wbops.source_inventory import (
    get_source_stock_summary,
    list_source_stock_scopes,
)
from wbops.source_status import get_source_status

st.set_page_config(page_title="WB Operations Intelligence", page_icon="📦", layout="wide")
init_db()


@st.cache_data(ttl=60)
def _collection_audit_report():
    return audit_collection_integrity()

st.title("WB Operations Intelligence")
st.caption("Локальная операционная аналитика · Demo mode / CSV import")

summary = get_summary()
source_status = get_source_status()
canonical = source_status["canonical_dataset"]
raw_staging = source_status["raw_api_staging"]
normalization = source_status["normalization"]
collection = source_status["collection"]
collection_audit = _collection_audit_report()

st.subheader("Состояние источников данных")
origin_labels = {
    "synthetic_demo": "Синтетическое демо",
    "csv_import": "Импортированный CSV",
    "other_import": "Другой канонический импорт",
    "missing": "Нет канонических данных",
}
canonical_label = (
    "Набор загружен" if canonical["status"] == "normalized" else "Данные отсутствуют"
)
normalization_label = (
    f"Спецификация v{normalization['contract_version']} · канонический mapper не включён · source landing: {normalization['source_landing_state']}"
    if normalization["implementation_state"] == "not_implemented"
    else normalization["implementation_state"]
)
source_col, staging_col, normalization_col = st.columns(3)
source_col.metric("Канонический набор", canonical_label)
staging_col.metric(
    "Raw API staging",
    f"{raw_staging['page_count']} страниц",
    help="Raw-страницы сохраняются отдельно. Для typed landing используй stage-wb с --account-scope; канонические KPI не изменяются.",
)
normalization_col.metric("Нормализация WB", normalization_label)
st.caption(
    f"Происхождение: {origin_labels.get(canonical['origin'], canonical['origin'])} · "
    f"Строк в канонических таблицах: {canonical['row_count']} · "
    f"Последняя загрузка: {canonical['loaded_at'] or '—'}"
)

source_names = {
    "wildberries_statistics_orders": "Statistics · заказы",
    "wildberries_statistics_sales": "Statistics · продажи",
    "wildberries_analytics_wb_warehouses": "Остатки на складах WB",
    "wildberries_analytics_seller_warehouses": "Остатки на складах продавца",
    "wildberries_analytics_order_feed": "Order Feed",
}
health_labels = {
    "healthy": "Завершено",
    "stale": "Устарело",
    "partial": "Частично · лимит страниц",
    "paused": "Приостановлено",
    "stalled": "Курсор не продвинулся",
    "in_progress": "Выполняется",
    "interrupted": "Возможно, прервано",
    "unknown": "Неизвестно",
}
freshness_labels = {
    "fresh": "Свежие данные",
    "stale": "Устарели",
    "unknown": "Нет успешного получения",
}
warning_labels = {
    "page_budget_reached": "достигнут лимит страниц — остались страницы для продолжения",
    "collection_paused": "выгрузка остановилась из-за ошибки",
    "cursor_stalled": "курсор источника повторился или пошёл назад",
    "collection_in_progress": "выгрузка ещё не завершена",
    "collection_may_be_interrupted": "выгрузка давно не обновлялась и могла прерваться",
    "stale_data": "последняя успешная выгрузка старше порога свежести",
    "no_successful_fetch_timestamp": "нет времени успешного получения страницы",
    "fetch_timestamp_in_future": "время последнего получения находится в будущем",
}
collection_warnings = []
for item in collection["latest_by_source"]:
    messages = [
        warning_labels[code]
        for code in item["warning_codes"]
        if code in warning_labels
    ]
    if messages:
        collection_warnings.append(
            f"{source_names.get(item['source'], item['source'])}: "
            + ", ".join(messages)
        )
if collection_warnings:
    st.warning(
        "Контроль синхронизации: " + "; ".join(collection_warnings)
    )
if collection_audit["issue_count"]:
    st.warning(
        "Аудит журнала выгрузки: найдено "
        f"{collection_audit['issue_count']} несоответствий. "
        "Подробности доступны в детализации источников."
    )
elif collection_audit["run_count"]:
    st.caption(
        "Аудит журнала: проверено "
        f"{collection_audit['checked_page_count']} страниц, "
        "ошибок согласованности не найдено."
    )

source_rows = [
    {
        "Источник": item["label"],
        "Страниц": item["page_count"],
        "Raw-записей": item["record_count"],
        "Типизированных страниц": item["landing_page_count"],
        "Типизированных записей": item["landing_record_count"],
        "Проверено": item["landing_validated_count"],
        "Карантин": item["landing_quarantined_count"],
        "Последнее получение": item["last_fetched_at"] or "—",
        "Состояние": (
            "Типизировано, но не канонизировано"
            if item["status"] == "typed_source_landing"
            else "Сохранено, не нормализовано"
            if item["status"] == "staged_not_normalized"
            else "Нет загруженных страниц"
        ),
    }
    for item in raw_staging["sources"]
]
with st.expander("Детализация источников и канонических таблиц"):
    st.dataframe(pd.DataFrame(source_rows), use_container_width=True, hide_index=True)
    collection_rows = [
        {
            "Источник": source_names.get(item["source"], item["source"]),
            "Состояние прохода": health_labels.get(item["health_status"], item["health_status"]),
            "Свежесть": freshness_labels.get(item["freshness_status"], item["freshness_status"]),
            "Страниц": item["page_count"],
            "Записей": item["record_count"],
            "Есть продолжение": "Да" if item["has_more_pages"] else "Нет",
            "Последнее получение": item["last_fetched_at"] or "—",
            "Возраст, ч": (
                round(item["age_seconds"] / 3600, 1)
                if item["age_seconds"] is not None else "—"
            ),
        }
        for item in collection["latest_by_source"]
    ]
    if collection_rows:
        st.caption(
            "Последний проход по каждому источнику. Порог устаревания — 24 часа "
            "(операционный ориентир, не SLA Wildberries)."
        )
        st.dataframe(
            pd.DataFrame(collection_rows),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption("Управляемая пагинация WB API ещё не запускалась.")

    st.caption(
        "Аудит проверяет локальную цепочку курсоров, счётчики, raw-страницы и SHA-256. "
        "Он не подменяет сверку с внешним общим количеством записей: WB не для всех "
        "источников публикует такой итог, а offset-выгрузка остатков не считается "
        "атомарным снимком."
    )
    audit_source_rows = [
        {
            "Источник": source_names.get(item["source"], item["source"]),
            "Проходов": item["run_count"],
            "Неполных проходов": item["incomplete_run_count"],
            "Проверено страниц": item["checked_page_count"],
            "Проверено записей": item["checked_record_count"],
            "Несоответствий": item["issue_count"],
        }
        for item in collection_audit["by_source"]
    ]
    if audit_source_rows:
        st.dataframe(
            pd.DataFrame(audit_source_rows),
            use_container_width=True,
            hide_index=True,
        )
    audit_issue_rows = [
        {
            "Источник": source_names.get(item["source"], item["source"]),
            "Код проверки": item["code"],
            "Количество": item["count"],
        }
        for item in collection_audit["issues"]
    ]
    if audit_issue_rows:
        st.dataframe(
            pd.DataFrame(audit_issue_rows),
            use_container_width=True,
            hide_index=True,
        )
    elif collection_audit["run_count"]:
        st.caption("Ошибок целостности журнала не обнаружено.")
    table_labels = {
        "products": "Товары",
        "sales": "Продажи и возвраты",
        "orders": "Заказы",
        "stock_snapshots": "Снимки остатков",
        "inventory_movements": "Складские движения",
    }
    st.dataframe(
        pd.DataFrame([
            {"Каноническая таблица": table_labels[name], "Строк": count}
            for name, count in canonical["table_counts"].items()
        ]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        "Raw API staging и типизированный Order Feed landing не считаются каноническими данными. "
        "Order Feed landing сохраняет исходные поля и карантин; автоматический mapper в продажи/заказы/остатки ещё не реализован."
    )


st.divider()
st.subheader("Складские данные из API Wildberries")
st.caption(
    "Отдельный read-only обзор типизированных выгрузок. Эти показатели не меняют "
    "канонические остатки и не являются бухгалтерской сверкой."
)

stock_scopes = list_source_stock_scopes(DEFAULT_DB_PATH)
if not stock_scopes:
    st.info(
        "Завершённых выгрузок складских отчётов пока нет. "
        "Сначала запусти wbops wb-collect для одного из складских источников."
    )
else:
    selected_stock_scope = st.selectbox(
        "Профиль выгрузки",
        options=stock_scopes,
        help="Локальный несекретный псевдоним, указанный в --account-scope.",
        key="source_stock_account_scope",
    )
    stock_summary = get_source_stock_summary(
        DEFAULT_DB_PATH, account_scope=selected_stock_scope
    )
    stock_status_labels = {
        "complete": "Полная по локальным проверкам",
        "previous_complete_available": "Показана предыдущая завершённая выгрузка",
        "no_complete_collection": "Нет завершённой выгрузки",
        "not_collected": "Нет выгрузки",
        "typed_landing_missing": "Нет типизированного слоя",
        "integrity_mismatch": "Ошибка целостности",
        "quarantined_rows": "Есть строки в карантине",
        "duplicate_rows": "Есть повторяющиеся товаро-складские ключи",
    }
    stock_table = []
    for item in stock_summary["sources"]:
        stock_table.append(
            {
                "Источник": item["label"],
                "Состояние": stock_status_labels.get(item["status"], item["status"]),
                "Страниц": item["page_count"],
                "Строк": item["row_count"],
                "Проверено": item["validated_count"],
                "Карантин": item["quarantined_count"],
                "Товаров": item["distinct_product_count"],
                "Размеров": item["distinct_variant_count"],
                "Складов": item["distinct_warehouse_count"],
                item["quantity_label"]: (
                    item["quantity_total"]
                    if item["quantity_total"] is not None
                    else "Не рассчитывается"
                ),
                "Проверенная часть, шт.": item["validated_quantity_subtotal"],
            }
        )
    st.dataframe(
        pd.DataFrame(stock_table),
        use_container_width=True,
        hide_index=True,
    )
    for item in stock_summary["sources"]:
        st.caption(f"**{item['label']}.** {item['meaning']}")
        if item["status"] == "previous_complete_available":
            st.warning(
                f"{item['label']}: есть более новая незавершённая попытка "
                f"({item['latest_attempt_status']}). Показана предыдущая завершённая "
                "выгрузка; полный итог временно скрыт."
            )
        elif item["status"] == "no_complete_collection":
            st.warning(
                f"{item['label']}: последний проход не завершён "
                f"({item['latest_attempt_status']}). Полный итог недоступен."
            )
        elif item["status"] == "quarantined_rows":
            st.warning(
                f"{item['label']}: {item['quarantined_count']} строк отправлено "
                "в карантин. Показана только сумма проверенной части; полный итог скрыт."
            )
        elif item["status"] == "duplicate_rows":
            st.warning(
                f"{item['label']}: найдены повторяющиеся ключи товар / размер / склад. "
                "Итоговая сумма скрыта, чтобы не завысить количество."
            )
        elif item["status"] == "integrity_mismatch":
            st.error(
                f"{item['label']}: счётчики коллектора, raw staging и typed landing "
                "не совпадают. Итоговая сумма скрыта."
            )
        elif item["status"] == "typed_landing_missing":
            st.warning(
                f"{item['label']}: типизированный слой отсутствует. "
                "Повторно загрузи выгрузку через stage-wb с --account-scope."
            )
        if item["status"] == "complete":
            st.caption(
                f"Проверенный локально диапазон получения: {item['observed_from']} — "
                f"{item['observed_to']}. Фильтр по nmId: "
                f"{'включён (' + str(item['filter_item_count']) + ')' if item['filter_applied'] else 'не задан'}."
            )
        if item["source"] == "wildberries_analytics_wb_warehouses":
            if item["transit_metrics_complete"]:
                st.caption(
                    f"Отдельно в пути к покупателям: {item['in_way_to_client_total']:,} шт.; "
                    f"возвращается от покупателей: {item['in_way_from_client_total']:,} шт."
                    .replace(",", " ")
                )
            elif item["status"] == "complete":
                st.caption(
                    "Транзитные поля отсутствуют хотя бы в одной проверенной строке; "
                    "их полный итог не показывается."
                )
    st.caption(
        "Важно: завершённый проход подтверждает целостность локального журнала и landing-слоя, "
        "но offset-выгрузка остатков не является атомарным снимком Wildberries. "
        "Повторяющиеся ключи и карантин блокируют полный итог. Эти значения не записываются "
        "в stock_snapshots.on_hand и не участвуют в канонических KPI или сверке."
    )


if canonical["origin"] == "synthetic_demo":
    st.info("DEMO MODE · Все значения синтетические и не относятся к реальному кабинету продавца.")
elif canonical["origin"] == "csv_import":
    st.info("Загружен канонический набор из CSV.")
elif canonical["origin"] == "missing":
    st.warning("Канонические данные ещё не загружены. Выполните wbops demo или импортируйте CSV-набор.")
    st.code("wbops demo\nstreamlit run app.py", language="bash")
    st.stop()
else:
    st.caption(f"Источник канонического набора: {canonical['source_label'] or 'не указан'}")

source_label = summary["source_label"]
source_kind = summary["source_kind"]
if source_kind == "synthetic_demo":
    st.info(f"DEMO MODE · {source_label}. Все значения синтетические и не относятся к реальному кабинету продавца.")
else:
    st.caption(f"Источник: {source_label} · Последняя загрузка: {summary['loaded_at'] or 'не указана'}")

st.caption(
    f"База данных: {DEFAULT_DB_PATH} · Снимок остатков: {summary['snapshot_date'] or 'не загружен'} · "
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
    if unverifiable:
        st.warning(
            "Часть SKU / складов нельзя проверить из-за неполных снимков или движений."
        )
        st.dataframe(unverifiable, use_container_width=True, hide_index=True)
    if not discrepancies and not unverifiable:
        st.success("Все проверяемые пары SKU / склад совпали.")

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
