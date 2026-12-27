(() => {
  "use strict";
  const { crops, sources } = JSON.parse(
    document.getElementById("eco-config").textContent,
  );
  let rows = [],
    attempt = 0;
  const params = new URLSearchParams(location.search);
  const el = (id) => document.getElementById(id),
    [c, y, p, d] = ["crop", "year", "prov", "dist"].map(el),
    years = Object.keys(sources)
      .map(Number)
      .sort((a, b) => b - a),
    fmt = (v) =>
      v > 0 && v < 0.01
        ? "&lt;0.01"
        : v.toLocaleString("ko-KR", {
            maximumFractionDigits: 2,
            minimumFractionDigits: 2,
          });
  const key = (x) =>
    x === "전라북도" ? "전북특별자치도" : x === "강원도" ? "강원특별자치도" : x;
  function opts(o, L, placeholder = "", val = "") {
    o.replaceChildren();
    if (placeholder) o.add(new Option(placeholder, ""));
    for (const x of L) o.add(new Option(x + (o === y ? "년" : ""), x));
    if ([...o.options].some((t) => t.value === String(val))) o.value = val;
    o.disabled = !L.length;
  }
  const names = [
    "콩",
    "쌀",
    "감자",
    "고추",
    ...Object.keys(crops)
      .filter((n) => !["콩", "쌀", "감자", "고추"].includes(n))
      .sort((a, b) => a.localeCompare(b, "ko")),
  ];
  opts(c, names, "", params.get("crop") || "콩");
  opts(y, years, "", params.get("year") || years[0]);
  let initial = true;
  function share(part, total) {
    return total
      ? `<small>(${((100 * part) / total).toFixed(1)}%)</small>`
      : "";
  }
  function bar(a, b, max) {
    return `<div class="bar" aria-hidden="true"><i style="width:${(a / (max || 1)) * 100}%"></i><i style="width:${(b / (max || 1)) * 100}%"></i></div>`;
  }
  function render() {
    const Y = +y.value,
      here = rows.filter((r) => r[0] === Y),
      P = here.filter((r) => r[1] && !r[2]);
    opts(
      p,
      P.map((r) => r[1]).sort((a, b) => a.localeCompare(b, "ko")),
      "전국",
      P.find(
        (r) => key(r[1]) === key(initial ? params.get("province") : p.value),
      )?.[1],
    );
    const D = here.filter((r) => p.value && r[1] === p.value && r[2]);
    opts(
      d,
      D.map((r) => r[2]).sort((a, b) => a.localeCompare(b, "ko")),
      p.value ? "전체" : "시도 먼저 선택",
      initial ? params.get("district") : d.value,
    );
    initial = false;
    const u = new URLSearchParams({ crop: c.value, year: y.value });
    if (p.value) u.set("province", p.value);
    if (d.value) u.set("district", d.value);
    history.replaceState(null, "", "?" + u.toString());
    const hist = years.map((n) =>
        rows.find(
          (r) => r[0] === n && key(r[1]) === key(p.value) && r[2] === d.value,
        ),
      ),
      now = hist[years.indexOf(Y)],
      last = hist[years.indexOf(Y - 1)];
    el("scope").textContent = [Y + "년", p.value || "전국", d.value, c.value]
      .filter(Boolean)
      .join(" · ");
    el("total").innerHTML = now
      ? fmt(now[5]) + " <small>ha</small>"
      : "자료 없음";
    const dif = now && last && last[5] ? (now[5] / last[5] - 1) * 100 : null;
    el("delta").textContent =
      dif === null
        ? "전년 비교 자료 없음"
        : `전년 대비 ${Math.abs(dif).toFixed(1)}% ${dif > 0 ? "증가" : dif < 0 ? "감소" : "변동 없음"}`;
    el("parts").innerHTML = now
      ? `<div class="split"><div><i class="dot"></i>유기<b>${fmt(now[3])} ha ${share(now[3], now[5])}</b></div><div><i class="dot two"></i>무농약<b>${fmt(now[4])} ha ${share(now[4], now[5])}</b></div></div>` +
        bar(...now.slice(3))
      : "선택한 연도에는 이 품목의 통계가 없습니다.";
    const mx = Math.max(...hist.map((r) => r?.[5] || 0));
    el("trend").innerHTML =
      '<div class="line title"><span>연도</span><span>유기</span><span>무농약</span><span>합계</span></div>' +
      hist
        .map(
          (r, i) =>
            `<div class="line ${years[i] === Y ? "focus" : ""}"><span>${years[i]}</span><span>${r ? fmt(r[3]) : "—"}</span><span>${r ? fmt(r[4]) : "—"}</span><b>${r ? fmt(r[5]) : "—"}</b>${r ? bar(r[3], r[4], mx) : ""}</div>`,
        )
        .join("");
    const group = (p.value ? D : P).sort((a, b) => b[5] - a[5]);
    el("rtitle").textContent =
      (p.value ? p.value + " 시군구" : "시도별") + " 비교";
    el("hint").textContent = group.length
      ? "지역을 누르면 해당 지역의 추이를 볼 수 있습니다."
      : "지역별 자료 없음";
    const list = el("rank");
    list.replaceChildren();
    group.forEach((r, i) => {
      const b = document.createElement("button"),
        name = r[2] || r[1];
      b.className = "place";
      b.innerHTML =
        `<span><em>${i + 1}</em><span class="loc"></span></span><b>${fmt(r[5])} ›</b>` +
        bar(r[3], r[4], group[0][5]);
      b.querySelector(".loc").textContent = name;
      b.onclick = () => {
        if (p.value) d.value = name;
        else p.value = name;
        render();
        el("scope").scrollIntoView({ block: "center" });
      };
      list.append(b);
    });
    list.scrollTop = 0;
    el("src").textContent = `농관원 ${Y}년 인증통계 ↗`;
    el("src").href = sources[Y].page;
    el("more").hidden = c.value !== "콩";
    el("extra").textContent =
      `CSV에는 ${c.value}의 ${years.at(-1)}~${years[0]}년 전국·시도·시군구별 자료가 들어 있습니다. 지역 단위를 섞어 합산하지 마세요.`;
  }
  // 파일명은 빌드한 목록에서만 가져온다. 응답이 늦어져도 다른 품목에 섞지 않는다.
  async function load() {
    const token = ++attempt,
      name = c.value,
      hash = crops[name];
    rows = [];
    el("result").hidden = true;
    el("problem").hidden = false;
    el("retry").hidden = true;
    el("message").textContent = "자료를 불러오는 중입니다.";
    p.disabled = d.disabled = y.disabled = true;
    try {
      if (!/^[a-f0-9]{64}$/.test(hash)) throw Error("hash");
      const response = await fetch(
        "./static/eco/" + hash.slice(0, 16) + ".json",
      );
      if (!response.ok) throw Error("status");
      const bytes = await response.arrayBuffer();
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      if (
        Array.from(new Uint8Array(digest), (n) =>
          n.toString(16).padStart(2, "0"),
        ).join("") !== hash
      )
        throw Error("version");
      const file = JSON.parse(new TextDecoder().decode(bytes));
      if (file.crop !== name || !Array.isArray(file.rows) || !file.rows.length)
        throw Error("crop");
      if (token !== attempt) return;
      rows = file.rows;
      y.disabled = false;
      render();
      el("problem").hidden = true;
      el("result").hidden = false;
    } catch (err) {
      if (token !== attempt) return;
      el("message").textContent = "통계 자료를 불러오지 못했습니다.";
      el("retry").hidden = false;
    }
  }
  c.onchange = () => {
    p.value = "";
    d.value = "";
    load();
  };
  el("retry").onclick = load;
  y.onchange = d.onchange = render;
  p.onchange = () => {
    d.value = "";
    render();
  };
  el("download").onclick = () => {
    const cells = [
      [
        "연도",
        "품목",
        "지역단위",
        "시도",
        "시군구",
        "유기 재배계획면적(ha)",
        "무농약 재배계획면적(ha)",
        "합계(ha)",
      ],
      ...rows.map(([n, s, t, ...v]) => [
        n,
        c.value,
        t ? "시군구" : s ? "시도" : "전국",
        s,
        t,
        ...v,
      ]),
    ];
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob(["\ufeff" + cells.map((r) => r.join(",")).join("\r\n")], {
        type: "text/csv;charset=utf-8",
      }),
    );
    a.download = `팜나우_${c.value}_친환경_재배계획면적.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  };
  load();
})();
