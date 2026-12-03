window.electionScenarios = (() => {
  const coalition = 'Coalition';
  const oneNation = 'One Nation';
  const other = 'Other parties and independents';
  const generalLabels = new Set(['Others', 'Other parties', 'Independent', 'Independents']);
  const colour = {
    Coalition: '#315d92', Labor: '#b34548', Greens: '#20694e', 'One Nation': '#b96a2e',
    'Victorian Socialists': '#8a4c78', Unallocated: '#b8bbb2',
  };
  const previous = new Map();

  function parties(record) {
    const seats = new Map([[coalition, 0], ['Labor', 0], ['Greens', 0], [oneNation, 0]]);
    for (const { party, won, likely } of record.data.rows) {
      const name = generalLabels.has(party) ? other : party;
      if (won + likely || seats.has(name)) seats.set(name, (seats.get(name) || 0) + won + likely);
    }
    if (!seats.has(other)) seats.set(other, 0);
    return seats;
  }

  function renderScenario(id, record, formatTime) {
    const root = document.getElementById(id);
    const get = selector => root.querySelector(selector);
    const sourceNote = get('.scenario-source');
    if (!record) {
      if (!previous.has(id)) sourceNote.textContent = 'A validated ABC allocation is currently unavailable.';
      return;
    }

    const isCouncil = id === 'council-simulator';
    const size = isCouncil ? 40 : 88;
    const seats = parties(record);
    const unallocated = record.data.unallocated;
    const signature = JSON.stringify([unallocated, [...seats].sort()]);
    const last = previous.get(id);
    if (last?.signature === signature && last.asOf === record.as_of) return;
    const source = document.createElement('a');
    source.href = record.source;
    source.textContent = isCouncil ? 'ABC won or likely' : 'ABC Assembly calls';
    const stamp = document.createElement('time');
    stamp.dateTime = record.as_of;
    stamp.textContent = formatTime(record.as_of);
    sourceNote.replaceChildren(source, ' · ', stamp);
    previous.set(id, { signature, asOf: record.as_of });
    if (last?.signature === signature) return;
    if (last) sourceNote.append(' · Allocation changed. Scenario reset.');
    get('.scenario-body').hidden = false;

    const baseline = [...seats].filter(([, total]) => total)
      .sort((a, b) => b[1] - a[1]).map(([party, total]) => party + ' ' + total);
    get('.scenario-baseline').textContent = baseline.join(' · ') + '. ' + unallocated + ' unallocated.';

    const controls = get('.scenario-sliders');
    const reset = get('.scenario-reset');
    const support = get('.scenario-switch input');
    const strip = get('.strip');
    const legend = get('.legend');
    const remaining = get('.scenario-remaining');
    const result = get('.scenario-result');
    const allocations = new Map();
    controls.replaceChildren();
    reset.hidden = !unallocated && !isCouncil;

    function draw() {
      let open = unallocated;
      for (const {input} of allocations.values()) open -= input.valueAsNumber;
      const totals = new Map(seats);
      for (const [party, {input, output}] of allocations) {
        const value = input.valueAsNumber;
        input.max = value + open;
        output.value = value;
        totals.set(party, totals.get(party) + value);
      }
      remaining.textContent = open + (open === 1 ? ' seat remains unallocated.' : ' seats remain unallocated.');
      strip.replaceChildren();
      legend.replaceChildren();
      for (const [party, count] of [...totals, ['Unallocated', open]]) {
        if (!count) continue;
        const segment = document.createElement('span');
        segment.style.cssText = 'width:' + (count / size * 100) + '%;background:' + (colour[party] || '#777c76');
        strip.append(segment);
        const label = document.createElement('span');
        const key = document.createElement('i');
        key.className = 'key';
        key.setAttribute('aria-hidden', 'true');
        key.style.background = colour[party] || '#777c76';
        label.append(key, party + ' ' + count);
        legend.append(label);
      }

      if (isCouncil) {
        const votes = totals.get(coalition) + (support.checked ? totals.get(oneNation) : 0);
        result.textContent = votes + ' of 40 seats supporting the bill. ' + (
          votes >= 21 ? 'Meets the full-chamber benchmark.' : (21 - votes) + ' short of the full-chamber benchmark.'
        );
      } else {
        const contenders = [...totals].filter(([party, count]) => party !== coalition && party !== other && count);
        const best = Math.max(0, ...contenders.map(([, count]) => count));
        const leaders = contenders.filter(([, count]) => count === best).map(([party]) => party);
        result.textContent = leaders.length === 0 ? 'No seats assigned to a named non-government party.'
          : (leaders.length === 1 ? leaders[0] + ' leads' : leaders.join(', ') + ' tie')
            + ' among named non-government parties on ' + best + (best === 1 ? ' seat.' : ' seats.');
      }
    }

    if (unallocated) {
      for (const party of seats.keys()) {
        const label = document.createElement('label');
        const output = document.createElement('output');
        const input = document.createElement('input');
        input.type = 'range';
        input.min = 0;
        input.max = unallocated;
        input.value = 0;
        input.setAttribute('aria-label', party + ' additional seats');
        label.append(party + ' ', output, input);
        controls.append(label);
        allocations.set(party, {input, output});
        input.addEventListener('input', draw);
      }
    }
    if (support) support.onchange = draw;
    reset.onclick = () => {
      for (const {input} of allocations.values()) input.value = 0;
      if (support) support.checked = true;
      draw();
    };
    draw();
  }

  return {
    render(media, formatTime) {
      renderScenario('opposition', media.abc_assembly, formatTime);
      renderScenario('council-simulator', media.abc_council, formatTime);
    },
  };
})();
