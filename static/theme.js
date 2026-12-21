/**
 * REDPULSE Global Theme Manager
 * Provides instant theme switching, localStorage persistence, accessibility,
 * cross-tab synchronization, and seamless integration across all roles & pages.
 */

(function () {
  'use strict';

  const STORAGE_KEY = 'redpulse_theme';

  const SUN_SVG = `<svg class="theme-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="5"></circle><line x1="12" y1="1" x2="12" y2="3"></line><line x1="12" y1="21" x2="12" y2="23"></line><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"></line><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"></line><line x1="1" y1="12" x2="3" y2="12"></line><line x1="21" y1="12" x2="23" y2="12"></line><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"></line><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"></line></svg>`;
  const MOON_SVG = `<svg class="theme-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path></svg>`;

  function getSavedTheme() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved === 'dark' || saved === 'light') {
        return saved;
      }
    } catch (e) {
      // Storage unavailable or disabled
    }
    return 'light'; // Default to Light Mode as per user specification
  }

  function applyTheme(theme, notify = true) {
    const root = document.documentElement;
    root.setAttribute('data-theme', theme);

    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch (e) {
      // Graceful fallback if localStorage is restricted
    }

    // Update all theme toggle buttons across navbar, sidebar, mobile menu
    updateToggleButtons(theme);

    if (notify) {
      window.dispatchEvent(
        new CustomEvent('redpulse:themechange', { detail: { theme } })
      );
    }
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute('data-theme') || getSavedTheme();
    const next = current === 'dark' ? 'light' : 'dark';
    applyTheme(next, true);
  }

  function updateToggleButtons(theme) {
    const isDark = theme === 'dark';
    const buttons = document.querySelectorAll('[data-theme-toggle], .theme-toggle-btn');

    buttons.forEach((btn) => {
      btn.setAttribute('aria-pressed', isDark ? 'true' : 'false');
      btn.setAttribute(
        'aria-label',
        isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode'
      );
      btn.setAttribute('title', isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode');

      // Update icon and label text
      const iconWrap = btn.querySelector('.theme-icon-wrap') || btn;
      const label = btn.querySelector('.theme-label');

      if (label) {
        label.textContent = isDark ? 'Light Mode' : 'Dark Mode';
      }

      const iconEl = btn.querySelector('.theme-icon');
      if (iconEl) {
        iconEl.outerHTML = isDark ? SUN_SVG : MOON_SVG;
      } else if (!label) {
        btn.innerHTML = (isDark ? SUN_SVG : MOON_SVG) + `<span class="sr-only">${isDark ? 'Light Mode' : 'Dark Mode'}</span>`;
      }
    });
  }

  // Cross-tab theme synchronization
  window.addEventListener('storage', (e) => {
    if (e.key === STORAGE_KEY && (e.newValue === 'light' || e.newValue === 'dark')) {
      applyTheme(e.newValue, true);
    }
  });

  // DOM ready binder
  function initTheme() {
    const currentTheme = getSavedTheme();
    applyTheme(currentTheme, false);

    // Attach click handlers to any existing and dynamically added theme toggles
    document.addEventListener('click', (e) => {
      const toggle = e.target.closest('[data-theme-toggle], .theme-toggle-btn');
      if (toggle) {
        e.preventDefault();
        toggleTheme();
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initTheme);
  } else {
    initTheme();
  }

  // Export to global scope for programmatic access if needed
  window.RedPulseTheme = {
    get: () => document.documentElement.getAttribute('data-theme') || getSavedTheme(),
    set: (t) => applyTheme(t, true),
    toggle: toggleTheme,
  };
})();
