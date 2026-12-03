(() => {
  const root = document.documentElement;
  const system = matchMedia('(prefers-color-scheme: dark)');
  let choice;
  try { choice = localStorage.getItem('victoria-election-theme'); } catch {}
  if (!['paper', 'dim'].includes(choice)) choice = null;

  function apply() {
    const dim = choice ? choice === 'dim' : system.matches;
    root.dataset.electionTheme = dim ? 'dim' : 'paper';
    document.querySelector('[name="theme-color"]')?.setAttribute('content', dim ? '#1b2420' : '#f6f3ec');
    document.querySelector('[data-election-theme-toggle]')?.setAttribute('aria-pressed', String(dim));
  }

  apply();
  system.addEventListener('change', apply);
  document.addEventListener('DOMContentLoaded', () => {
    const toggle = document.querySelector('[data-election-theme-toggle]');
    if (!toggle) return;
    apply();
    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      choice = root.dataset.electionTheme === 'dim' ? 'paper' : 'dim';
      try { localStorage.setItem('victoria-election-theme', choice); } catch {}
      apply();
    });
  });
})();
