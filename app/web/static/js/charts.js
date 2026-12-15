(() => {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const COLORS = ["#E58A3A", "#3C78D8", "#CBD3DC", "#A9B6C6"];
  const fmt = value => {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    if (Math.abs(n) >= 10000) return new Intl.NumberFormat(undefined, {maximumFractionDigits: 1}).format(n);
    if (Math.abs(n) < 0.001 && n !== 0) return n.toExponential(2);
    return new Intl.NumberFormat(undefined, {maximumFractionDigits: 2}).format(n);
  };
  const svgNode = (tag, attrs = {}, text) => {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, String(value)));
    if (text !== undefined) node.textContent = String(text);
    return node;
  };
  const addText = (svg, x, y, text, className = "tick-label", attrs = {}) => {
    const node = svgNode("text", {x, y, class: className, ...attrs}, text);
    svg.appendChild(node);
    return node;
  };
  const addLine = (svg, x1, y1, x2, y2, className = "grid-line") => {
    svg.appendChild(svgNode("line", {x1, y1, x2, y2, class: className}));
  };
  const dataPairs = (x, y) => {
    const points = [];
    for (let i = 0; i < Math.min(x.length, y.length); i++) {
      const raw = y[i];
      const value = raw === null || raw === undefined || raw === "" ? null : Number(raw);
      points.push({x: x[i], y: Number.isFinite(value) ? value : null, index: i});
    }
    return points;
  };
  const niceMax = value => {
    if (!Number.isFinite(value) || value <= 0) return 1;
    const power = Math.pow(10, Math.floor(Math.log10(value)));
    const fraction = value / power;
    return (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10) * power;
  };
  const baseSvg = (title, height = 430) => {
    const svg = svgNode("svg", {
      viewBox: `0 0 920 ${height}`,
      role: "img",
      "aria-label": title,
      class: "chart-svg",
      preserveAspectRatio: "xMidYMid meet"
    });
    svg.appendChild(svgNode("title", {}, title));
    return svg;
  };
  const axisFrame = (svg, opts = {}) => {
    const {width = 920, height = 430, left = 78, right = 28, top = 26, bottom = 78} = opts;
    const plot = {x: left, y: top, w: width - left - right, h: height - top - bottom};
    const max = niceMax(opts.max || 1);
    for (let i = 0; i <= 4; i++) {
      const y = plot.y + plot.h - (i / 4) * plot.h;
      addLine(svg, plot.x, y, plot.x + plot.w, y, i === 0 ? "axis-line" : "grid-line");
      addText(svg, plot.x - 12, y + 4, fmt(max * i / 4), "tick-label", {"text-anchor": "end"});
    }
    addLine(svg, plot.x, plot.y, plot.x, plot.y + plot.h, "axis-line");
    if (opts.xTitle) addText(svg, plot.x + plot.w / 2, height - 12, opts.xTitle, "axis-label", {"text-anchor": "middle"});
    if (opts.yTitle) {
      const text = addText(svg, 17, plot.y + plot.h / 2, opts.yTitle, "axis-label", {"text-anchor": "middle"});
      text.setAttribute("transform", `rotate(-90 17 ${plot.y + plot.h / 2})`);
    }
    return {plot, max};
  };
  const wrapLabel = (label, maxChars = 14) => {
    const value = String(label);
    if (value.length <= maxChars) return [value];
    const words = value.split(/\s+/);
    const lines = [];
    let line = "";
    words.forEach(word => {
      if (!line) line = word;
      else if ((line + " " + word).length <= maxChars) line += " " + word;
      else { lines.push(line); line = word; }
    });
    if (line) lines.push(line);
    return lines.slice(0, 2);
  };

  function renderBar(chart) {
    const series = chart.data?.[0] || {};
    const labels = (series.x || []).map(value => String(value));
    const values = (series.y || []).map(Number);
    const pairs = labels.map((label, i) => ({label, value: values[i]})).filter(x => Number.isFinite(x.value));
    if (!pairs.length) throw new Error("No valid category values.");

    const minValue = Math.min(0, ...pairs.map(item => item.value));
    const maxValue = Math.max(0, ...pairs.map(item => item.value));
    const range = maxValue - minValue || 1;
    const horizontal = pairs.some(item => item.label.length > 13) || pairs.length > 8;
    const height = horizontal ? Math.max(380, 110 + pairs.length * 36) : 430;
    const svg = baseSvg(chart.title || "Bar chart", height);
    const valueAt = fraction => minValue + range * fraction;

    if (horizontal) {
      const left = Math.min(310, Math.max(150, ...pairs.map(p => Math.min(42, p.label.length) * 7 + 22)));
      const plot = {x: left, y: 30, w: 920 - left - 48, h: height - 76};
      const baseline = plot.x + ((0 - minValue) / range) * plot.w;
      for (let i = 0; i <= 4; i++) {
        const fraction = i / 4;
        const x = plot.x + plot.w * fraction;
        addLine(svg, x, plot.y, x, plot.y + plot.h, i === 0 ? "axis-line" : "grid-line");
        addText(svg, x, plot.y + plot.h + 20, fmt(valueAt(fraction)), "tick-label", {"text-anchor": "middle"});
      }
      pairs.forEach((item, i) => {
        const row = plot.h / pairs.length;
        const y = plot.y + i * row + row * .18;
        const barHeight = Math.max(8, row * .62);
        const valueX = plot.x + ((item.value - minValue) / range) * plot.w;
        addText(svg, plot.x - 12, y + barHeight * .78, item.label.length > 42 ? item.label.slice(0, 39) + "…" : item.label, "tick-label", {"text-anchor": "end"});
        const rectX = Math.min(baseline, valueX);
        const rectWidth = Math.max(1, Math.abs(valueX - baseline));
        const rect = svgNode("rect", {x: rectX, y, width: rectWidth, height: barHeight, rx: 4, fill: COLORS[i % COLORS.length], class: "data-mark"});
        rect.appendChild(svgNode("title", {}, `${item.label}: ${fmt(item.value)}`));
        svg.appendChild(rect);
        const labelX = item.value >= 0 ? Math.min(valueX + 8, 900) : Math.max(valueX - 8, plot.x + 4);
        addText(svg, labelX, y + barHeight * .78, fmt(item.value), "tick-label", {"text-anchor": item.value >= 0 ? "start" : "end"});
      });
      addLine(svg, baseline, plot.y, baseline, plot.y + plot.h, "axis-line");
    } else {
      const height = 430;
      const plot = {x: 78, y: 26, w: 814, h: 326};
      const baseline = plot.y + plot.h - ((0 - minValue) / range) * plot.h;
      for (let i = 0; i <= 4; i++) {
        const fraction = i / 4;
        const y = plot.y + plot.h - plot.h * fraction;
        addLine(svg, plot.x, y, plot.x + plot.w, y, i === 0 ? "axis-line" : "grid-line");
        addText(svg, plot.x - 12, y + 4, fmt(valueAt(fraction)), "tick-label", {"text-anchor": "end"});
      }
      const band = plot.w / pairs.length;
      const barWidth = Math.min(62, band * .64);
      pairs.forEach((item, i) => {
        const x = plot.x + i * band + (band - barWidth) / 2;
        const valueY = plot.y + plot.h - ((item.value - minValue) / range) * plot.h;
        const rectY = Math.min(baseline, valueY);
        const rectHeight = Math.max(1, Math.abs(valueY - baseline));
        const rect = svgNode("rect", {x, y: rectY, width: barWidth, height: rectHeight, rx: 4, fill: COLORS[i % COLORS.length], class: "data-mark"});
        rect.appendChild(svgNode("title", {}, `${item.label}: ${fmt(item.value)}`));
        svg.appendChild(rect);
        const label = item.label.length > 12 ? item.label.slice(0, 10) + "…" : item.label;
        const tick = addText(svg, x + barWidth / 2, plot.y + plot.h + 19, label, "tick-label", {"text-anchor": "middle"});
        if (item.label.length > 12) tick.appendChild(svgNode("title", {}, item.label));
      });
      addLine(svg, plot.x, baseline, plot.x + plot.w, baseline, "axis-line");
      if (chart.layout?.xaxis?.title) addText(svg, plot.x + plot.w / 2, height - 12, chart.layout.xaxis.title.text || chart.layout.xaxis.title, "axis-label", {"text-anchor": "middle"});
      if (chart.layout?.yaxis?.title) {
        const label = addText(svg, 17, plot.y + plot.h / 2, chart.layout.yaxis.title.text || chart.layout.yaxis.title, "axis-label", {"text-anchor": "middle"});
        label.setAttribute("transform", `rotate(-90 17 ${plot.y + plot.h / 2})`);
      }
    }
    return svg;
  }

  function renderHistogram(chart) {
    const raw = chart.data?.[0]?.x || [];
    const values = raw.map(Number).filter(Number.isFinite);
    if (!values.length) throw new Error("No numeric values are available.");
    const min = Math.min(...values), max = Math.max(...values);
    const binCount = Math.min(18, Math.max(5, Math.ceil(Math.sqrt(values.length))));
    const range = max - min || 1;
    const counts = Array(binCount).fill(0);
    values.forEach(value => {
      const index = Math.min(binCount - 1, Math.floor((value - min) / range * binCount));
      counts[index]++;
    });
    const svg = baseSvg(chart.title || "Histogram");
    const {plot} = axisFrame(svg, {max: Math.max(...counts), xTitle: chart.layout?.xaxis?.title, yTitle: chart.layout?.yaxis?.title});
    const band = plot.w / binCount;
    counts.forEach((count, i) => {
      const h = plot.h * count / niceMax(Math.max(...counts));
      const rect = svgNode("rect", {x: plot.x + i * band + 1, y: plot.y + plot.h - h, width: Math.max(1, band - 2), height: h, rx: 2, fill: COLORS[0], opacity: .86, class: "data-mark"});
      const lower = min + range * i / binCount, upper = min + range * (i + 1) / binCount;
      rect.appendChild(svgNode("title", {}, `${fmt(lower)} to ${fmt(upper)}: ${count} observations`));
      svg.appendChild(rect);
    });
    [0, .25, .5, .75, 1].forEach(fraction => {
      const x = plot.x + fraction * plot.w;
      addText(svg, x, plot.y + plot.h + 20, fmt(min + fraction * range), "tick-label", {"text-anchor": "middle"});
    });
    return svg;
  }

  function renderLineOrScatter(chart, isLine) {
    const series = chart.data?.[0] || {};
    const points = dataPairs(series.x || [], series.y || []);
    const validPoints = points.filter(point => Number.isFinite(point.y));
    if (!validPoints.length) throw new Error("No valid paired observations are available.");

    const xNumeric = points.length > 0 && points.every(point =>
      point.x !== null && point.x !== undefined && point.x !== "" && Number.isFinite(Number(point.x))
    );
    const xCoordinate = point => xNumeric ? Number(point.x) : point.index;
    const xValues = points.map(xCoordinate);
    const xMin = Math.min(...xValues), xMax = Math.max(...xValues);
    const yValues = validPoints.map(point => point.y);
    const yMin = Math.min(0, ...yValues);
    const yMax = Math.max(0, ...yValues);
    const adjustedYMin = yMin === yMax ? yMin - 1 : yMin;
    const adjustedYMax = yMin === yMax ? yMax + 1 : yMax;
    const svg = baseSvg(chart.title || (isLine ? "Line chart" : "Scatter plot"));
    const plot = {x: 78, y: 26, w: 814, h: 326};
    const xp = value => plot.x + ((value - xMin) / (xMax - xMin || 1)) * plot.w;
    const yp = value => plot.y + plot.h - ((value - adjustedYMin) / (adjustedYMax - adjustedYMin)) * plot.h;
    for (let i = 0; i <= 4; i++) {
      const fraction = i / 4;
      const value = adjustedYMin + (adjustedYMax - adjustedYMin) * fraction;
      const y = plot.y + plot.h - plot.h * fraction;
      addLine(svg, plot.x, y, plot.x + plot.w, y, i === 0 ? "axis-line" : "grid-line");
      addText(svg, plot.x - 12, y + 4, fmt(value), "tick-label", {"text-anchor": "end"});
    }
    addLine(svg, plot.x, plot.y, plot.x, plot.y + plot.h, "axis-line");
    addLine(svg, plot.x, plot.y + plot.h, plot.x + plot.w, plot.y + plot.h, "axis-line");

    if (isLine) {
      const commands = [];
      let segmentOpen = false;
      points.forEach(point => {
        if (!Number.isFinite(point.y)) {
          segmentOpen = false;
          return;
        }
        const command = segmentOpen ? "L" : "M";
        commands.push(`${command} ${xp(xCoordinate(point))} ${yp(point.y)}`);
        segmentOpen = true;
      });
      if (commands.length) {
        svg.appendChild(svgNode("path", {
          d: commands.join(" "), fill: "none", stroke: COLORS[1],
          "stroke-width": 3, "stroke-linejoin": "round", "stroke-linecap": "round"
        }));
      }
    }

    validPoints.forEach(point => {
      const x = xp(xCoordinate(point)), y = yp(point.y);
      const circle = svgNode("circle", {
        cx: x, cy: y, r: isLine ? 4 : 4.8,
        fill: isLine ? COLORS[0] : COLORS[1], class: "data-mark"
      });
      const label = xNumeric ? fmt(point.x) : String(point.x);
      circle.appendChild(svgNode("title", {}, `${label}: ${fmt(point.y)}`));
      svg.appendChild(circle);
    });

    const labelStep = Math.max(1, Math.ceil(points.length / 7));
    points.forEach((point, index) => {
      if (index % labelStep === 0 || index === points.length - 1) {
        const x = xp(xCoordinate(point));
        const text = String(point.x);
        addText(svg, x, plot.y + plot.h + 20, text.length > 12 ? text.slice(0, 10) + "…" : text, "tick-label", {"text-anchor": "middle"});
      }
    });
    const xTitle = chart.layout?.xaxis?.title?.text || chart.layout?.xaxis?.title;
    const yTitle = chart.layout?.yaxis?.title?.text || chart.layout?.yaxis?.title;
    if (xTitle) addText(svg, plot.x + plot.w / 2, 418, xTitle, "axis-label", {"text-anchor": "middle"});
    if (yTitle) {
      const label = addText(svg, 17, plot.y + plot.h / 2, yTitle, "axis-label", {"text-anchor": "middle"});
      label.setAttribute("transform", `rotate(-90 17 ${plot.y + plot.h / 2})`);
    }
    return svg;
  }

  function quantile(sorted, q) {
    if (!sorted.length) return 0;
    const position = (sorted.length - 1) * q;
    const base = Math.floor(position), rest = position - base;
    return sorted[base + 1] === undefined ? sorted[base] : sorted[base] + rest * (sorted[base + 1] - sorted[base]);
  }
  function renderBox(chart) {
    const values = (chart.data?.[0]?.y || []).map(Number).filter(Number.isFinite).sort((a,b)=>a-b);
    if (!values.length) throw new Error("No numeric values are available.");
    const min = values[0], max = values[values.length - 1];
    const q1 = quantile(values,.25), median = quantile(values,.5), q3 = quantile(values,.75);
    const iqr = q3 - q1, low = Math.max(min, q1 - 1.5 * iqr), high = Math.min(max, q3 + 1.5 * iqr);
    const svg = baseSvg(chart.title || "Box plot");
    const margin = {left: 82, right: 35, top: 32, bottom: 60};
    const plot = {x: margin.left, y: margin.top, w: 920 - margin.left - margin.right, h: 320};
    const range = max - min || 1;
    const x = value => plot.x + (value - min) / range * plot.w;
    for (let i=0;i<=4;i++) {
      const value = min + range*i/4, px=x(value);
      addLine(svg,px,plot.y,px,plot.y+plot.h,i===0?"axis-line":"grid-line");
      addText(svg,px,plot.y+plot.h+22,fmt(value),"tick-label",{"text-anchor":"middle"});
    }
    const cy = plot.y + plot.h/2;
    addLine(svg,x(low),cy,x(high),cy,"axis-line");
    addLine(svg,x(low),cy-18,x(low),cy+18,"axis-line");
    addLine(svg,x(high),cy-18,x(high),cy+18,"axis-line");
    svg.appendChild(svgNode("rect",{x:x(q1),y:cy-52,width:Math.max(2,x(q3)-x(q1)),height:104,rx:6,fill:COLORS[1],opacity:.28,stroke:COLORS[1],"stroke-width":2}));
    addLine(svg,x(median),cy-52,x(median),cy+52,"axis-line");
    svg.appendChild(svgNode("line",{x1:x(median),y1:cy-52,x2:x(median),y2:cy+52,stroke:COLORS[0],"stroke-width":3}));
    addText(svg,x(low),cy+82,`Lower ${fmt(low)}`,"tick-label",{"text-anchor":"middle"});
    addText(svg,x(median),cy-68,`Median ${fmt(median)}`,"tick-label",{"text-anchor":"middle"});
    addText(svg,x(high),cy+82,`Upper ${fmt(high)}`,"tick-label",{"text-anchor":"middle"});
    addText(svg,plot.x,410,chart.layout?.yaxis?.title || "Observed values","axis-label");
    return svg;
  }

  function renderHeatmap(chart) {
    const series = chart.data?.[0] || {};
    const labelsX = (series.x || []).map(String), labelsY = (series.y || []).map(String);
    const matrix = series.z || [];
    if (!matrix.length) throw new Error("No correlation matrix is available.");
    const svg = baseSvg(chart.title || "Correlation heatmap", 530);
    const left = 190, top = 28, right = 44, bottom = 95;
    const cell = Math.min(54, (920-left-right)/Math.max(1,labelsX.length), (530-top-bottom)/Math.max(1,labelsY.length));
    const width = cell * labelsX.length, height = cell * labelsY.length;
    labelsY.forEach((label, row) => {
      addText(svg,left-12,top+row*cell+cell*.62,label.length>23?label.slice(0,20)+"…":label,"tick-label",{"text-anchor":"end"});
      (matrix[row] || []).forEach((value,col)=>{
        const number = Number(value);
        const positive = Number.isFinite(number) && number >= 0;
        const opacity = Number.isFinite(number) ? Math.min(.88,Math.max(.12,Math.abs(number))) : .07;
        const fill = positive ? `rgba(229,138,58,${opacity})` : `rgba(60,120,216,${opacity})`;
        const rect=svgNode("rect",{x:left+col*cell,y:top+row*cell,width:cell-2,height:cell-2,rx:3,fill,stroke:"rgba(203,211,220,.18)","stroke-width":.6,class:"data-mark"});
        rect.appendChild(svgNode("title",{},`${labelsY[row]} × ${labelsX[col]}: ${Number.isFinite(number)?fmt(number):"Not available"}`));
        svg.appendChild(rect);
        if(cell>=35 && Number.isFinite(number)) addText(svg,left+col*cell+cell/2,top+row*cell+cell*.62,number.toFixed(2),"tick-label",{"text-anchor":"middle"});
      });
    });
    labelsX.forEach((label,col)=>{
      const x=left+col*cell+cell/2;
      const tick=addText(svg,x,top+height+14,label.length>13?label.slice(0,11)+"…":label,"tick-label",{"text-anchor":"start"});
      tick.setAttribute("transform",`rotate(45 ${x} ${top+height+14})`);
    });
    addText(svg,left,505,"Blue = negative association · Orange = positive association","axis-label");
    return svg;
  }

  function arcPath(cx, cy, radius, startAngle, endAngle) {
    const x1 = cx + radius * Math.cos(startAngle), y1 = cy + radius * Math.sin(startAngle);
    const x2 = cx + radius * Math.cos(endAngle), y2 = cy + radius * Math.sin(endAngle);
    const large = endAngle - startAngle > Math.PI ? 1 : 0;
    return `M ${cx} ${cy} L ${x1} ${y1} A ${radius} ${radius} 0 ${large} 1 ${x2} ${y2} Z`;
  }
  function renderPie(chart) {
    const data=chart.data?.[0]||{}, labels=data.labels||[], values=(data.values||[]).map(Number);
    const pairs=labels.map((label,i)=>({label:String(label),value:values[i]})).filter(item=>Number.isFinite(item.value)&&item.value>0);
    const total=pairs.reduce((sum,item)=>sum+item.value,0);
    if(!total) throw new Error("No positive category totals are available.");
    const svg=baseSvg(chart.title||"Category share",440);
    const cx=290,cy=210,r=150,inner=data.hole?68:0;
    let angle=-Math.PI/2;
    pairs.forEach((item,index)=>{
      const next=angle+item.value/total*Math.PI*2;
      const path=svgNode("path",{d:arcPath(cx,cy,r,angle,next),fill:COLORS[index%COLORS.length],stroke:"#0C1A2E","stroke-width":3,class:"data-mark"});
      path.appendChild(svgNode("title",{},`${item.label}: ${fmt(item.value)} (${(item.value/total*100).toFixed(1)}%)`));
      svg.appendChild(path);
      const ly=84+index*34;
      svg.appendChild(svgNode("rect",{x:555,y:ly-11,width:11,height:11,rx:3,fill:COLORS[index%COLORS.length]}));
      addText(svg,575,ly,String(item.label).length>34?String(item.label).slice(0,31)+"…":item.label,"tick-label");
      addText(svg,880,ly,`${(item.value/total*100).toFixed(1)}%`,"tick-label",{"text-anchor":"end"});
      angle=next;
    });
    if(inner) {
      svg.appendChild(svgNode("circle",{cx,cy,r:inner,fill:"#0C1A2E"}));
      addText(svg,cx,cy-3,fmt(total),"axis-label",{"text-anchor":"middle"});
      addText(svg,cx,cy+17,"TOTAL","tick-label",{"text-anchor":"middle"});
    }
    return svg;
  }

  function buildChart(chart) {
    switch (chart.type) {
      case "bar": return renderBar(chart);
      case "histogram": return renderHistogram(chart);
      case "scatter": return renderLineOrScatter(chart,false);
      case "line": return renderLineOrScatter(chart,true);
      case "box": return renderBox(chart);
      case "heatmap": return renderHeatmap(chart);
      case "pie": return renderPie(chart);
      default: throw new Error(`Unsupported chart type: ${chart.type || "unknown"}`);
    }
  }

  function download(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = filename; link.className = "download-helper";
    document.body.appendChild(link); link.click(); link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function exportChart(svg, filename, format) {
    const clone = svg.cloneNode(true);
    clone.setAttribute("xmlns", NS);
    clone.setAttribute("width", "1400");
    const height = Math.round(1400 * (Number(svg.viewBox.baseVal.height) / Number(svg.viewBox.baseVal.width)));
    clone.setAttribute("height", String(height));
    const source = new XMLSerializer().serializeToString(clone);
    const blob = new Blob([source], {type:"image/svg+xml;charset=utf-8"});
    if (format === "svg") { download(blob, `${filename}.svg`); return; }
    const image = new Image();
    const objectUrl = URL.createObjectURL(blob);
    image.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = 1400; canvas.height = height;
      const context = canvas.getContext("2d");
      context.fillStyle = "#0C1A2E";
      context.fillRect(0,0,canvas.width,canvas.height);
      context.drawImage(image,0,0,canvas.width,canvas.height);
      canvas.toBlob(png => { if(png) download(png,`${filename}.png`); URL.revokeObjectURL(objectUrl); },"image/png");
    };
    image.onerror = () => URL.revokeObjectURL(objectUrl);
    image.src = objectUrl;
  }

  function initialise(container) {
    if (container.dataset.chartReady === "true") return;
    container.dataset.chartReady = "true";
    container.addEventListener("keydown", event => {
      const maxScroll = Math.max(0, container.scrollWidth - container.clientWidth);
      if (maxScroll <= 2) return;
      let nextScroll = null;
      if (event.key === "ArrowLeft") nextScroll = container.scrollLeft - 120;
      else if (event.key === "ArrowRight") nextScroll = container.scrollLeft + 120;
      else if (event.key === "Home") nextScroll = 0;
      else if (event.key === "End") nextScroll = maxScroll;
      if (nextScroll === null) return;
      event.preventDefault();
      container.scrollTo({left: Math.min(maxScroll, Math.max(0, nextScroll)), behavior: "auto"});
    });
    try {
      const chart = JSON.parse(container.dataset.chart || "{}");
      const svg = buildChart(chart);
      container.replaceChildren(svg);
      const card = container.closest(".chart-card") || container.parentElement;
      const actions = document.createElement("div");
      actions.className = "chart-actions";
      ["PNG", "SVG"].forEach(format => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "text-button";
        button.textContent = `Export ${format}`;
        button.setAttribute("aria-label", `Export ${chart.title || "chart"} as ${format}`);
        button.addEventListener("click", () => exportChart(svg, `dataforge-${chart.id || "chart"}`, format.toLowerCase()));
        actions.appendChild(button);
      });
      card.appendChild(actions);
    } catch (error) {
      container.innerHTML = "";
      const message = document.createElement("p");
      message.className = "chart-fallback";
      message.textContent = "This chart could not be rendered from the available result data.";
      container.appendChild(message);
      console.error("DataForge chart rendering failed:", error);
    }
  }

  function start() {
    document.querySelectorAll(".plotly-chart[data-chart]").forEach(initialise);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once:true});
  else start();
})();
