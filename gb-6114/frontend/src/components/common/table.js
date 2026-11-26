import { el } from "../../utils/dom.js";
import { cell } from "../../utils/format.js";

export function table(headings, rows, label) {
  return el("div", {class: "table-scroll", tabindex: 0, "aria-label": label, role: "region"},
    el("table", {},
      el("thead", {}, el("tr", {}, headings.map(text => el("th", {scope: "col"}, text)))),
      el("tbody", {}, rows.map(row => el("tr", {}, row.map(value => el("td", {}, value instanceof Node ? value : cell(value))))))));
}

export function resultTable(records) {
  const keys = [...new Set(records.flatMap(Object.keys))];
  const bandKeys = new Set(["重量档", "槽宽档"]);
  const displayValue = (key, value) => {
    if (Array.isArray(value)) return value.length ? value.join("、") : "不限";
    if ((value === null || value === undefined || value === "") && bandKeys.has(key)) return "不限";
    return value;
  };
  return table(keys, records.map(record => keys.map(key => displayValue(key, record[key]))), "业务结果明细");
}
