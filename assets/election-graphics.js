window.electionGraphics = (() => {
  const colours = {
    Coalition: '#315d92', Liberal: '#315d92', Labor: '#b34548', Greens: '#20694e',
    'One Nation': '#b96a2e', 'Victorian Socialists': '#8a4c78', Independent: '#665a83',
  };
  const number = new Intl.NumberFormat('en-AU');
  const percent = new Intl.NumberFormat('en-AU', { style: 'percent', maximumFractionDigits: 2 });
  const date = new Intl.DateTimeFormat('en-AU', {
    timeZone: 'Australia/Melbourne', day: 'numeric', month: 'short',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZoneName: 'short',
  });
  let renderedReview;
  let verifiedRequest;
  let pendingReview;
  let currentSections;
  let publishedMedia = {};

  const mediaTypes = {
    abc_assembly: { title: 'Assembly — ABC calls', kind: 'media_calls', total: 88 },
    abc_council: { title: 'Council — ABC won or likely', kind: 'media_won_or_likely', total: 40 },
  };

  function validMedia(record, type) {
    if (!record || !Number.isFinite(Date.parse(record.as_of))
        || typeof record.source !== 'string' || !/^https:\/\/www\.abc\.net\.au\//.test(record.source)) return false;
    const data = record.data;
    if (data?.kind !== type.kind || !Array.isArray(data.rows) || !data.rows.length
        || !Number.isInteger(data.unallocated) || data.unallocated < 0) return false;
    const parties = new Set();
    let total = data.unallocated;
    for (const row of data.rows) {
      if (!row) return false;
      const {party, won, likely} = row;
      if (typeof party !== 'string' || !party.trim() || parties.has(party)
          || !Number.isInteger(won) || !Number.isInteger(likely)
          || won < 0 || likely < 0 || (type.kind === 'media_calls' && likely !== 0)) return false;
      parties.add(party);
      total += won + likely;
    }
    return total === type.total;
  }

  function updatePublishedMedia(chambers) {
    for (const [key, type] of Object.entries(mediaTypes)) {
      const panel = chambers.find(chamber => chamber?.title === type.title);
      if (!panel || !Array.isArray(panel.rows) || panel.rows.some(row => !row)) continue;
      const unallocated = panel.rows.filter(row => row.party === 'Unallocated');
      if (unallocated.length !== 1) continue;
      const record = {
        as_of: panel.source?.as_of,
        source: panel.source?.url,
        data: {
          kind: type.kind,
          combined: type.kind === 'media_won_or_likely',
          rows: panel.rows.filter(row => row.party !== 'Unallocated')
            .map(row => ({ party: row.party, won: row.seats, likely: 0 })),
          unallocated: unallocated[0].seats,
        },
      };
      if (validMedia(record, type) &&
          (!publishedMedia[key] || Date.parse(record.as_of) >= Date.parse(publishedMedia[key].as_of))) {
        publishedMedia[key] = record;
      }
    }
  }

  function latestMedia(sections) {
    const media = {};
    for (const [key, type] of Object.entries(mediaTypes)) {
      const structured = sections[key];
      const published = publishedMedia[key];
      if (validMedia(structured, type) &&
          (!published || Date.parse(structured.as_of) >= Date.parse(published.as_of))) {
        media[key] = structured;
      } else if (published) {
        media[key] = published;
      }
    }
    return media;
  }

  function add(parent, tag, text, css) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (css) el.className = css;
    parent.append(el);
    return el;
  }

  function time(value) {
    const parsed = new Date(value);
    if (!Number.isFinite(parsed.getTime())) throw Error('Invalid observation date');
    return date.format(parsed);
  }

  function source(parent, label, record) {
    const url = new URL(record.source);
    if (url.protocol !== 'https:') throw Error('Invalid source URL');
    const a = add(parent, 'a', label);
    a.href = url.href;
    parent.append(' · ');
    const observed = add(parent, 'time', time(record.as_of));
    observed.dateTime = record.as_of;
  }

  function swatch(el, party) {
    const colour = Object.hasOwn(colours, party) ? colours[party] : '#777c76';
    el.style.setProperty('--party-colour', colour);
  }

  function graphic(parent, title, label) {
    const figure = add(parent, 'figure', undefined, 'election-graphic');
    const caption = add(figure, 'figcaption', undefined, 'graphic-heading');
    add(caption, 'h2', title);
    add(caption, 'p', label);
    return figure;
  }

  function seatChart(parent, title, total, abc, official, progress) {
    const majority = Math.floor(total / 2) + 1;
    const { data } = abc;
    const rows = data.rows
      .map(({ party, won, likely }) => ({ party, won, likely, total: won + likely }))
      .filter(row => row.total > 0)
      .sort((a, b) => b.total - a.total || a.party.localeCompare(b.party, 'en-AU'));
    if (rows.reduce((sum, row) => sum + row.total, data.unallocated) !== total) {
      throw Error('Invalid seat allocation');
    }
    const figure = graphic(parent, title, title === 'Assembly' ? 'ABC calls' : 'ABC won or likely');
    if (rows.length && rows[0].total !== rows[1]?.total) {
      const stat = add(figure, 'p', undefined, 'graphic-stat');
      add(stat, 'strong', number.format(rows[0].total));
      add(stat, 'span', rows[0].party + (title === 'Council' ? ' · won or likely' : ' seats'));
    }
    const chart = add(figure, 'div', undefined, 'seat-chart');
    chart.setAttribute('aria-hidden', 'true');

    function segment(party, seats, status) {
      if (!seats) return;
      const part = add(chart, 'span', undefined, 'seat-fill ' + status);
      swatch(part, party);
      part.style.width = (seats / total * 100) + '%';
    }

    for (const row of rows) {
      segment(row.party, row.won, data.combined ? 'combined' : 'won');
      segment(row.party, row.likely, 'likely');
    }
    segment('Unallocated', data.unallocated, 'open');
    const marker = add(chart, 'i', undefined, 'majority-mark');
    marker.style.left = ((majority / total) * 100) + '%';
    add(figure, 'p', majority + ' of ' + total + ' for a majority', 'graphic-caption');

    const legend = add(figure, 'ul', undefined, 'seat-legend');
    const allocations = data.unallocated ? [...rows, { party: 'Unallocated', total: data.unallocated }] : rows;
    for (const row of allocations) {
      const li = add(legend, 'li');
      const key = add(li, 'span', undefined, 'seat-key' + (row.party === 'Unallocated' ? ' open' : ''));
      key.setAttribute('aria-hidden', 'true');
      swatch(key, row.party);
      add(li, 'span', row.party);
      add(li, 'strong', number.format(row.total));
      if (row.likely) add(li, 'small', row.won + ' won, ' + row.likely + ' likely');
    }
    const footnotes = add(figure, 'div', undefined, 'graphic-footnotes');
    if (data.combined) add(footnotes, 'p', 'ABC combined won-or-likely totals.', 'graphic-footer');
    source(add(footnotes, 'p', undefined, 'graphic-footer'), 'ABC allocation', abc);
    if (official?.data.kind === 'official_declarations') {
      const p = add(footnotes, 'p', undefined, 'graphic-footer');
      const units = title === 'Assembly' ? 'districts' : 'regions';
      add(p, 'strong', official.data.declared + ' of ' + official.data.denominator + ' ' + units + ' declared');
      p.append(' · ');
      source(p, 'VEC', official);
    }
    if (progress && Number.isFinite(progress.data.enrolled_pct)) {
      const p = add(footnotes, 'p', undefined, 'graphic-footer');
      const label = progress.data.kind === 'recheck_progress' ? 'recheck ballots' : 'ballots counted';
      add(p, 'strong', percent.format(progress.data.enrolled_pct / 100) + ' of enrolment');
      p.append(' · ' + label + ' · ');
      source(p, 'VEC', progress);
    }
    return figure;
  }

  function progressChart(parent, title, record) {
    const { kind, enrolled, ballots, enrolled_pct, formal, informal } = record.data;
    const recheck = kind === 'recheck_progress';
    const figure = graphic(parent, title, recheck ? 'VEC recheck' : 'VEC first preferences');
    const stat = add(figure, 'p', undefined, 'graphic-stat');
    add(stat, 'strong', percent.format(enrolled_pct / 100));
    add(stat, 'span', 'of enrolled electors');
    const track = add(figure, 'div', undefined, 'progress-chart');
    track.setAttribute('aria-hidden', 'true');
    const fill = add(track, 'span');
    fill.style.width = (ballots / enrolled * 100) + '%';
    add(figure, 'p', number.format(ballots) + (recheck ? ' ballots rechecked' : ' ballots counted')
      + ' / ' + number.format(enrolled) + ' enrolled', 'graphic-footer');
    const details = add(figure, 'dl', undefined, 'progress-totals');
    add(details, 'dt', 'Formal');
    add(details, 'dd', number.format(formal));
    add(details, 'dt', 'Informal');
    add(details, 'dd', number.format(informal));
    source(add(figure, 'p', undefined, 'graphic-footer graphic-footnotes'), 'VEC source', record);
  }

  function candidateChart(parent, title, label, rows, denominator, record, caption) {
    const figure = graphic(parent, title, label);
    const stat = add(figure, 'p', undefined, 'graphic-stat');
    add(stat, 'strong', number.format(denominator));
    add(stat, 'span', 'formal votes in this count');
    const list = add(figure, 'ul', undefined, 'candidate-bars');
    for (const row of [...rows].sort((a, b) => b.votes - a.votes)) {
      const ratio = denominator ? row.votes / denominator : 0;
      const li = add(list, 'li');
      const name = add(li, 'span', row.candidate, 'candidate-name');
      add(name, 'span', row.party, 'candidate-party');
      const detail = add(li, 'span', denominator ? percent.format(ratio) : '—', 'candidate-detail');
      add(detail, 'small', number.format(row.votes) + ' votes');
      const track = add(li, 'span', undefined, 'candidate-track');
      track.setAttribute('aria-hidden', 'true');
      const fill = add(track, 'span', undefined, 'candidate-fill');
      fill.style.width = (ratio * 100) + '%';
      swatch(fill, row.party);
    }
    const footnotes = add(figure, 'div', undefined, 'graphic-footnotes');
    if (caption) add(footnotes, 'p', caption, 'graphic-footer');
    source(add(footnotes, 'p', undefined, 'graphic-footer'), 'VEC source', record);
    return figure;
  }

  function render(mode, sections, media) {
    const output = document.createDocumentFragment();
    if (mode === 'statewide') {
      const primary = sections.vec_assembly_primary;
      const recheck = sections.vec_assembly_recheck;
      const assembly = primary && (!recheck || new Date(primary.as_of) > new Date(recheck.as_of)) ? primary : recheck;
      const council = sections.vec_council_primary;
      const view = document.querySelector('[data-graphic-view][aria-pressed="true"]').dataset.graphicView;
      if (view === 'progress') {
        if (assembly) progressChart(output, 'Assembly', assembly);
        if (council) progressChart(output, 'Council', council);
      } else {
        if (media.abc_assembly) {
          seatChart(output, 'Assembly', 88, media.abc_assembly, sections.vec_assembly_declarations, assembly);
        }
        if (media.abc_council) {
          seatChart(output, 'Council', 40, media.abc_council, sections.vec_council_declarations, council);
        }
      }
    } else {
      const three = sections.vec_ivanhoe_3cp;
      const primary = sections.vec_ivanhoe_primary;
      if (three?.data.kind === 'indicative_3cp') {
        const newerPair = sections.vec_ivanhoe_2cp;
        const archived = newerPair && new Date(newerPair.as_of) > new Date(three.as_of);
        candidateChart(output, archived ? 'Earlier indicative 3CP' : 'Indicative three-candidate count',
          'VEC preferences', three.data.candidates, three.data.formal, three,
          'This count follows three candidates. The final pairing and margin come from the preference distribution.');
      }
      if (primary) {
        candidateChart(output, 'First preferences', primary.data.final ? 'VEC final' : 'VEC provisional',
          primary.data.rows, primary.data.formal, primary,
          percent.format(primary.data.enrolled_pct / 100) + ' of enrolled electors counted.');
      }
    }
    return output;
  }

  function draw(mode, sections) {
    const output = document.getElementById('election-graphics');
    const media = mode === 'statewide' ? latestMedia(sections) : {};
    if (mode === 'statewide') window.electionScenarios?.render(media, time);
    const figures = render(mode, sections, media);
    if (!figures.childElementCount) add(figures, 'p', 'No validated figures for this view. See the detailed results below.');
    output.replaceChildren(figures);
  }

  document.addEventListener('DOMContentLoaded', () => {
    const buttons = document.querySelectorAll('[data-graphic-view]');
    for (const button of buttons) {
      button.addEventListener('click', () => {
        for (const item of buttons) item.setAttribute('aria-pressed', String(item === button));
        if (currentSections) draw('statewide', currentSections);
      });
    }
  });

  async function refresh(mode, reviewedAt, chambers) {
    if (mode === 'statewide' && Array.isArray(chambers)) {
      updatePublishedMedia(chambers);
      draw(mode, currentSections || {});
    }
    const request = reviewedAt || 'latest';
    if (request === verifiedRequest || request === pendingReview) return;
    const status = document.getElementById('election-review');
    pendingReview = request;
    try {
      const response = await fetch('./election-snapshots.json?review=' + encodeURIComponent(request), { cache: 'no-store' });
      if (!response.ok) throw Error('Snapshot unavailable');
      const snapshot = await response.json();
      if (pendingReview !== request) return;
      if (snapshot.schema !== 1 || !snapshot.sections || !snapshot.reviewed_at) throw Error('Invalid snapshot');
      const dateLabel = time(snapshot.reviewed_at);
      if (renderedReview && new Date(snapshot.reviewed_at) < new Date(renderedReview)) throw Error('Older snapshot');
      draw(mode, snapshot.sections);
      currentSections = snapshot.sections;
      status.textContent = mode === 'statewide'
        ? 'Latest available figures · Each source is dated below'
        : 'Charts reviewed ' + dateLabel + ' · Source times below';
      renderedReview = snapshot.reviewed_at;
      if (reviewedAt === renderedReview) verifiedRequest = request;
      const switcher = document.getElementById('election-graphic-switcher');
      if (switcher) switcher.hidden = false;
    } catch {
      if (pendingReview !== request) return;
      if (mode === 'statewide' && !renderedReview) draw(mode, currentSections || {});
      const hasMedia = mode === 'statewide' && Object.keys(latestMedia(currentSections || {})).length;
      status.textContent = hasMedia
        ? 'Showing available figures · Each source is dated below'
        : renderedReview ? 'Showing graphics from the ' + time(renderedReview) + ' review.'
          : 'Current charts are unavailable. See the published figures below.';
    } finally {
      if (pendingReview === request) pendingReview = undefined;
    }
  }

  return { refresh };
})();
