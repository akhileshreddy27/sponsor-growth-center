import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from growth import actions, ui

s = ui.snap()
ui.page_header("Cash Collection", f"From confirmed value to money in the bank · as of {s.as_of:%d %b %Y}")
ui.show_flash()
st.warning("**Simulated layer.** The source data has no invoices or bank receipts and says confirmed value is *not* cash. "
           "Invoices/payments here are generated reproducibly from each confirmed cash deal using common fest payment terms "
           "(50/50 advance-balance, 100% advance net-15, or net-30 after the event). Payments you record are real app data.",
           icon="⚠️")

cs = s.cash_summary()
c = st.columns(5)
ui.kpi_card(c[0], "Confirmed cash value", ui.inr(cs["confirmed_cash_value_inr"]), f"+ {ui.inr(cs['confirmed_in_kind_value_inr'])} in-kind (not cash)", None, "SOURCE")
ui.kpi_card(c[1], "Invoiced", ui.inr(cs["invoiced_inr"]), f"not yet invoiced {ui.inr(cs['not_yet_invoiced_cash_inr'])}", None, "SIM")
ui.kpi_card(c[2], "Collected", ui.inr(cs["collected_inr"]), f"{ui.pct(cs['collection_rate_of_confirmed_cash'])} of confirmed cash", None, "SIM")
ui.kpi_card(c[3], "Collected before fest", ui.inr(cs["collected_before_event_inr"]), "the goal metric", None, "SIM")
ui.kpi_card(c[4], "Overdue", ui.inr(cs["overdue_inr"]), f"{cs['overdue_invoices']} invoices", "behind" if cs["overdue_invoices"] else None, "SIM")

st.write("")
inv = s.invoices
left, right = st.columns([1, 1])
with left:
    st.markdown("**Cash waterfall**")
    vals = [cs["confirmed_cash_value_inr"], -cs["not_yet_invoiced_cash_inr"], -cs["outstanding_inr"], cs["collected_inr"]]
    fig = go.Figure(go.Waterfall(x=["Confirmed cash", "Not invoiced", "Outstanding", "Collected"],
                                 measure=["absolute", "relative", "relative", "total"], y=vals[:3] + [0],
                                 text=[ui.inr(abs(v)) for v in vals], textposition="outside",
                                 decreasing={"marker": {"color": "#E39B1B"}}, totals={"marker": {"color": "#1E9E6A"}},
                                 increasing={"marker": {"color": "#2F5BEA"}}))
    fig.update_layout(height=330, margin=dict(l=10, r=10, t=20, b=10))
    st.plotly_chart(fig, width="stretch")
with right:
    st.markdown("**Collected by payment terms**")
    if len(inv):
        g = inv[inv["status"] != "void"].groupby("terms").agg(invoiced=("amount_inr", "sum"), paid=("paid_inr", "sum")).reset_index()
        fig = go.Figure()
        fig.add_bar(y=g["terms"], x=g["invoiced"], name="invoiced", orientation="h", marker_color="#C9D6FB")
        fig.add_bar(y=g["terms"], x=g["paid"], name="paid", orientation="h", marker_color="#1E9E6A")
        fig.update_layout(barmode="overlay", height=330, margin=dict(l=10, r=10, t=20, b=10), legend=dict(orientation="h", y=-0.2))
        st.plotly_chart(fig, width="stretch")
        st.caption("Post-event terms cannot count toward 'collected before the fest' — this is why initiative I1 (cash-collection discipline) makes advance terms the default.")

st.subheader("Invoices")
status_filter = st.multiselect("Status", ["overdue", "open", "partially_paid", "paid", "void"], default=["overdue", "open", "partially_paid"])
v = inv[inv["status"].isin(status_filter)] if status_filter else inv
st.dataframe(v[["invoice_id", "brand_name", "opportunity_id", "installment", "terms", "amount_inr", "paid_inr", "outstanding_inr",
                "issued_at", "due_at", "status", "days_overdue", "origin"]].sort_values("due_at"),
             hide_index=True, width="stretch", column_config={
                 "amount_inr": st.column_config.NumberColumn("amount ₹", format="₹%d"),
                 "paid_inr": st.column_config.NumberColumn("paid ₹", format="₹%d"),
                 "outstanding_inr": st.column_config.NumberColumn("outstanding ₹", format="₹%d"),
                 "issued_at": st.column_config.DatetimeColumn(format="DD MMM"),
                 "due_at": st.column_config.DatetimeColumn(format="DD MMM")})

st.subheader("Record a payment")
open_inv = inv[inv["status"].isin(["open", "overdue", "partially_paid"])]
if open_inv.empty:
    st.info("No open invoices as of this date.")
else:
    with st.form("pay"):
        lab = {f"{r.invoice_id} · {r.brand_name} · {r.installment} · outstanding ₹{r.outstanding_inr:,.0f}": r for r in open_inv.itertuples()}
        pick = st.selectbox("Invoice", list(lab))
        r = lab[pick]
        a, b, c3 = st.columns(3)
        amt = a.number_input("Amount ₹", min_value=1, max_value=int(r.outstanding_inr), value=int(r.outstanding_inr))
        dt = b.date_input("Received on", value=s.as_of)
        method = c3.selectbox("Method", ["bank transfer", "UPI", "cheque"])
        ref = st.text_input("Reference / UTR")
        if st.form_submit_button("Record payment", type="primary"):
            try:
                pid = actions.record_payment(ui.conn(), r.invoice_id, float(amt), dt, method, ref)
                ui.toast_ok(f"Recorded {pid}: ₹{amt:,.0f} for {r.brand_name}")
                st.rerun()
            except actions.ActionError as e:
                st.error(str(e))
