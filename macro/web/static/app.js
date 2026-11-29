// Gráficos con Chart.js. Sin build: funciones globales que llaman las plantillas.
const PALETTE = ['#1f6feb', '#0a7d4f', '#d97706', '#c0392b', '#6b2fb3', '#0e7490', '#db2777', '#475569', '#b7791f', '#65a30d'];
const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
const nf = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 2 });

function label(d, freq) {
  const [y, m, day] = d.split('-');
  if (freq === 'A') return y;
  if (freq === 'Q') return `T${Math.floor((+m - 1) / 3) + 1} ${y}`;
  if (freq === 'M') return `${MONTHS[+m - 1]} ${y}`;
  return `${day}/${m}/${y}`;
}

function drawSpark(canvas) {
  const values = JSON.parse(canvas.dataset.values || '[]');
  if (values.length < 2) return;
  const up = values[values.length - 1] >= values[0];
  new Chart(canvas, {
    type: 'line',
    data: { labels: values.map((_, i) => i), datasets: [{ data: values, borderColor: up ? '#0a7d4f' : '#c0392b',
      borderWidth: 1.5, pointRadius: 0, fill: true, backgroundColor: up ? 'rgba(10,125,79,.08)' : 'rgba(192,57,43,.08)', tension: .25 }] },
    options: { responsive: true, maintainAspectRatio: false, animation: false,
      plugins: { legend: { display: false }, tooltip: { enabled: false } },
      scales: { x: { display: false }, y: { display: false } } },
  });
}

function baseOptions(unit) {
  return {
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: true, position: 'bottom', labels: { boxWidth: 12, usePointStyle: true } },
      tooltip: { callbacks: { label: (c) => c.raw == null ? null : `${c.dataset.label}: ${nf.format(c.raw)} ${unit}` } },
    },
    scales: {
      x: { grid: { display: false }, ticks: { maxTicksLimit: 8, maxRotation: 0, color: '#6b7a90' } },
      y: { grid: { color: '#eef1f5' }, ticks: { color: '#6b7a90', callback: (v) => nf.format(v) } },
    },
  };
}

function seriesChart(canvas, obs, fc, unit, freq, rangesEl) {
  const fcFreq = fc.length ? 'M' : freq;
  let chart;
  function render(years) {
    let data = obs;
    if (years > 0 && obs.length) {
      const last = new Date(obs[obs.length - 1].date);
      const cutoff = new Date(last); cutoff.setFullYear(last.getFullYear() - years);
      data = obs.filter((o) => new Date(o.date) >= cutoff);
    }
    const labels = data.map((o) => label(o.date, freq));
    const hist = data.map((o) => o.value);
    const datasets = [{ label: 'Serie', data: hist, borderColor: PALETTE[0], backgroundColor: 'rgba(31,111,235,.08)',
      borderWidth: 2, pointRadius: data.length > 80 ? 0 : 2, fill: true, tension: .15 }];
    if (fc.length) {
      fc.forEach((p) => labels.push(label(p.date, fcFreq)));
      const pad = new Array(hist.length - 1).fill(null);
      const lastVal = hist[hist.length - 1];
      datasets.push({ label: 'Pronóstico (modelo)', data: [...pad, lastVal, ...fc.map((p) => p.yhat)],
        borderColor: '#6b2fb3', borderDash: [6, 4], borderWidth: 2, pointRadius: 0, fill: false });
      datasets.push({ label: 'Rango 80 %', data: [...pad, lastVal, ...fc.map((p) => p.hi80)],
        borderColor: 'transparent', backgroundColor: 'rgba(107,47,179,.12)', pointRadius: 0, fill: '+1' });
      datasets.push({ label: '', data: [...pad, lastVal, ...fc.map((p) => p.lo80)],
        borderColor: 'transparent', pointRadius: 0, fill: false });
    }
    if (chart) chart.destroy();
    const opts = baseOptions(unit);
    opts.plugins.legend.labels.filter = (item) => item.text !== '';
    chart = new Chart(canvas, { type: 'line', data: { labels, datasets }, options: opts });
  }
  rangesEl.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
    rangesEl.querySelectorAll('button').forEach((x) => x.classList.remove('active'));
    b.classList.add('active');
    render(+b.dataset.years);
  }));
  const freqDefault = { D: 5, M: 10, Q: 0, A: 0 }[freq];
  const btn = rangesEl.querySelector(`button[data-years="${freqDefault}"]`);
  rangesEl.querySelectorAll('button').forEach((x) => x.classList.toggle('active', x === btn));
  render(freqDefault);
}

function compareChart(canvas, data, ids, countryCodes, countries) {
  const dates = [...new Set(ids.flatMap((id) => data[id].map((o) => o.date)))].sort();
  const datasets = ids.map((id, i) => {
    const byDate = Object.fromEntries(data[id].map((o) => [o.date, o.value]));
    return { label: countries[countryCodes[i]] || countryCodes[i], data: dates.map((d) => byDate[d] ?? null),
      borderColor: PALETTE[i % PALETTE.length], backgroundColor: PALETTE[i % PALETTE.length],
      borderWidth: 2, pointRadius: 2, spanGaps: true, tension: .1 };
  });
  new Chart(canvas, { type: 'line', data: { labels: dates.map((d) => d.slice(0, 4)), datasets }, options: baseOptions('') });
}

// Gráfico multi-país del panel regional. `hist` = respuesta de /api/regional/{indicador}.
const REGION_COLORS = { ARG: '#1f6feb', BRA: '#0a7d4f', CHL: '#c0392b', URY: '#0e7490', PRY: '#d97706',
  BOL: '#6b2fb3', PER: '#b7791f', COL: '#db2777', MEX: '#475569' };

function regionalChart(canvas, hist, names, base, selected) {
  const codes = Object.keys(hist.series).filter((c) => hist.series[c].points.length);
  const dates = [...new Set(codes.flatMap((c) => hist.series[c].points.map((p) => p.date)))].sort();
  const datasets = codes.map((c) => {
    const byDate = Object.fromEntries(hist.series[c].points.map((p) => [p.date, p.value]));
    const color = REGION_COLORS[c] || '#888';
    const width = c === base ? 3.5 : c === selected ? 2.5 : 1.5;
    return { label: names[c] || c, data: dates.map((d) => byDate[d] ?? null), borderColor: color, backgroundColor: color,
      borderWidth: width, pointRadius: dates.length > 40 ? 0 : 2.5, spanGaps: false, tension: .1,
      order: c === base ? 0 : c === selected ? 1 : 2 };
  });
  const opts = baseOptions(hist.unit);
  opts.scales.x.ticks.callback = function (v) { return label(this.getLabelForValue(v), hist.frequency === 'A' ? 'A' : 'M'); };
  opts.plugins.tooltip.callbacks.title = (items) => items.length ? label(items[0].label, hist.frequency) : '';
  return new Chart(canvas, { type: 'line', data: { labels: dates, datasets }, options: opts });
}
