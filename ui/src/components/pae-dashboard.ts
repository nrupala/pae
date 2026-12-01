// Copyright (C) 2026 2351485 ALBERTA INC.
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * PAE Dashboard Component.
 * Fetches real data from the Python API server and renders portfolio overview.
 * Vanilla Web Component -- no framework, no dependencies.
 *
 * API endpoints used:
 * - GET /api/v1/dashboard/{portfolio_id} -> summary, allocation, top holdings
 * - GET /api/v1/portfolios -> list of portfolios
 *
 * All calls are same-origin: the engine serves this dashboard and
 * proxies the analytics data plane. The portfolio shown is the
 * shell's shared selection (portfolio-selection.ts), never a local
 * portfolios[0] guess.
 */

import { resolveSelectedPortfolioId } from '../portfolio-selection.js';

// Same-origin (Phase 3D, W5): the engine serves this dashboard and
// proxies the analytics data plane, so relative paths work at any
// configured port pair. Do not hardcode a host:port here again.
const API_BASE = '';

interface DashboardData {
  summary: {
    portfolio_id: string;
    holding_count: number;
    total_market_value: number;
    total_cost_basis: number;
    unrealized_pnl: number;
    unrealized_pnl_pct: number;
  };
  allocation: Record<string, number>;
  top_holdings: Array<{
    symbol: string;
    name: string;
    market_value: number;
    weight_pct: number;
    yield_pct: number;
    unrealized_pnl: number;
  }>;
  holding_count: number;
}

interface PortfolioListItem {
  id: string;
  name: string;
  holding_count: number;
  total_market_value: number;
}

class PaeDashboard extends HTMLElement {
  private shadow: ShadowRoot;
  private portfolioId: string = '';
  private data: DashboardData | null = null;
  private error: string = '';
  private loading: boolean = true;

  /** Create the dashboard component and attach its open shadow root. */
  constructor() {
    super();
    this.shadow = this.attachShadow({ mode: 'open' });
  }

  /** On connect, render the dashboard and start loading its data. */
  connectedCallback(): void {
    this.render();
    this.loadData();
  }

  /** Load the portfolio list, resolve the shell's selected portfolio, fetch its dashboard data, and re-render; on failure record the error message and clear the data. */
  private async loadData(): Promise<void> {
    this.loading = true;
    this.error = '';
    this.render();

    try {
      // First, get the list of portfolios
      const portfoliosResp = await fetch(`${API_BASE}/api/v1/portfolios`);
      if (!portfoliosResp.ok) {
        throw new Error(`Failed to fetch portfolios: ${portfoliosResp.status}`);
      }
      const portfoliosData = await portfoliosResp.json();
      const portfolios: PortfolioListItem[] = portfoliosData.portfolios || [];

      if (portfolios.length === 0) {
        this.loading = false;
        this.error = '';
        this.data = null;
        this.render();
        return;
      }

      // The shell's shared selection (defaults to the first
      // portfolio WITH holdings — Phase 3D, W1)
      this.portfolioId = resolveSelectedPortfolioId(portfolios);

      // Fetch dashboard data
      const dashResp = await fetch(`${API_BASE}/api/v1/dashboard/${this.portfolioId}`);
      if (!dashResp.ok) {
        throw new Error(`Failed to fetch dashboard: ${dashResp.status}`);
      }
      this.data = await dashResp.json();
      this.loading = false;
      this.error = '';
    } catch (e) {
      this.loading = false;
      this.error = e instanceof Error ? e.message : 'Unknown error';
      this.data = null;
    }

    this.render();
    this.drawAllocChart();
  }

  /** Feed the allocation pie chart with the dashboard's allocation entries, largest first, coloured from the fixed palette; does nothing without data or a chart element. */
  private drawAllocChart(): void {
    if (!this.data) return;
    const chart = this.shadow.querySelector('pae-chart#alloc-chart') as unknown as {
      setPie(d: unknown): void;
    } | null;
    if (!chart) return;
    const palette = ['#38bdf8', '#a78bfa', '#f472b6', '#fbbf24', '#34d399', '#fb7185', '#60a5fa', '#f97316'];
    const entries = Object.entries(this.data.allocation).sort((a, b) => b[1] - a[1]);
    chart.setPie(entries.map(([cls, pct], i) => ({
      label: cls.replace('_', ' '),
      value: pct,
      color: palette[i % palette.length],
    })));
  }

  /** Format a number with the en-CA locale and a fixed number of decimal places (two by default). */
  private fmt(value: number, decimals: number = 2): string {
    return value.toLocaleString('en-CA', {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  /** Format a number as a dollar amount with two decimal places. */
  private fmtCurrency(value: number): string {
    return '$' + this.fmt(value);
  }

  /** Format a number as a percentage value with two decimal places and a trailing % sign. */
  private fmtPct(value: number): string {
    return this.fmt(value) + '%';
  }

  /** Return the CSS class marking a P&L value positive or negative, or an empty value when it is zero. */
  private pnlClass(value: number): string {
    if (value > 0) return 'pae-metric-positive';
    if (value < 0) return 'pae-metric-negative';
    return '';
  }

  /** Build the loading-state HTML shown while dashboard data is being fetched. */
  private renderLoading(): string {
    return `
      <div style="text-align:center;padding:var(--space-16);color:var(--text-tertiary)">
        Loading portfolio data...
      </div>
    `;
  }

  /** Build the error-state HTML showing the load failure, a server hint and a retry button. */
  private renderError(): string {
    return `
      <div style="text-align:center;padding:var(--space-16)">
        <div style="color:var(--color-negative);margin-bottom:var(--space-4)">
          Failed to load dashboard
        </div>
        <div style="color:var(--text-tertiary);font-size:var(--font-size-sm)">
          ${this.error}
        </div>
        <div style="margin-top:var(--space-4);font-size:var(--font-size-sm);color:var(--text-tertiary)">
          Make sure the Python server is running: <code>uvicorn pae.server:app --port 3002</code>
        </div>
        <button onclick="this.getRootNode().host.connectedCallback()"
                style="margin-top:var(--space-4);padding:var(--space-2) var(--space-4);
                       background:var(--accent-primary);color:white;border:none;
                       border-radius:var(--radius-sm);cursor:pointer">
          Retry
        </button>
      </div>
    `;
  }

  /** Build the welcome/empty-state HTML shown when no portfolio data exists yet. */
  private renderEmpty(): string {
    return `
      <div style="text-align:center;padding:var(--space-16)">
        <div style="font-size:var(--font-size-xl);font-weight:700;color:var(--text-primary);margin-bottom:var(--space-4)">
          Welcome to PAE
        </div>
        <div style="color:var(--text-secondary);margin-bottom:var(--space-6)">
          Import your holdings to get started.
        </div>
        <div style="color:var(--text-tertiary);font-size:var(--font-size-sm)">
          Upload a CSV from your broker (IBKR, Questrade, Wealthsimple) or add holdings manually.
        </div>
      </div>
    `;
  }

  /** Build the dashboard HTML for loaded data: metric cards for value, cost basis and P&L, plus the allocation and top-holdings tables. */
  private renderDashboard(): string {
    if (!this.data) return this.renderEmpty();

    const s = this.data.summary;
    const alloc = this.data.allocation;
    const holdings = this.data.top_holdings;

    const allocRows = Object.entries(alloc)
      .sort((a, b) => b[1] - a[1])
      .map(([cls, pct]) => `
        <tr>
          <td>${cls.replace('_', ' ')}</td>
          <td class="numeric">${this.fmtPct(pct)}</td>
          <td>
            <div style="background:var(--bg-tertiary);border-radius:2px;height:8px;width:100%">
              <div style="background:var(--accent-primary);border-radius:2px;height:8px;width:${Math.min(pct, 100)}%"></div>
            </div>
          </td>
        </tr>
      `).join('');

    const holdingRows = holdings.map(h => `
      <tr>
        <td><strong>${h.symbol}</strong></td>
        <td style="color:var(--text-secondary);font-size:var(--font-size-xs)">${h.name}</td>
        <td class="numeric">${this.fmtCurrency(h.market_value)}</td>
        <td class="numeric">${this.fmtPct(h.weight_pct)}</td>
        <td class="numeric">${this.fmtPct(h.yield_pct)}</td>
        <td class="numeric ${this.pnlClass(h.unrealized_pnl)}">${this.fmtCurrency(h.unrealized_pnl)}</td>
      </tr>
    `).join('');

    return `
      <h2 style="font-size:var(--font-size-xl);font-weight:700;margin:0 0 var(--space-6);color:var(--text-primary)">
        Portfolio Dashboard
      </h2>

      <!-- Key Metrics -->
      <div class="pae-grid pae-grid-4" style="margin-bottom:var(--space-6)">
        <div class="pae-card">
          <div class="pae-metric">
            <div class="pae-metric-label">Net Asset Value</div>
            <div class="pae-metric-value">${this.fmtCurrency(s.total_market_value)}</div>
          </div>
        </div>
        <div class="pae-card">
          <div class="pae-metric">
            <div class="pae-metric-label">Cost Basis</div>
            <div class="pae-metric-value">${this.fmtCurrency(s.total_cost_basis)}</div>
          </div>
        </div>
        <div class="pae-card">
          <div class="pae-metric">
            <div class="pae-metric-label">Unrealized P&L</div>
            <div class="pae-metric-value ${this.pnlClass(s.unrealized_pnl)}">
              ${this.fmtCurrency(s.unrealized_pnl)}
            </div>
          </div>
        </div>
        <div class="pae-card">
          <div class="pae-metric">
            <div class="pae-metric-label">P&L %</div>
            <div class="pae-metric-value ${this.pnlClass(s.unrealized_pnl_pct)}">
              ${this.fmtPct(s.unrealized_pnl_pct)}
            </div>
          </div>
        </div>
      </div>

      <!-- Allocation + Holdings -->
      <div class="pae-grid pae-grid-2" style="margin-bottom:var(--space-6)">
        <div class="pae-card">
          <div class="pae-card-header">
            <span class="pae-card-title">Asset Allocation</span>
            <span style="font-size:var(--font-size-xs);color:var(--text-tertiary)">${s.holding_count} positions</span>
          </div>
          <pae-chart id="alloc-chart" type="pie" title="Asset allocation donut chart"></pae-chart>
          <table class="pae-table">
            <thead><tr><th>Class</th><th>Weight</th><th></th></tr></thead>
            <tbody>${allocRows || '<tr><td colspan="3" style="text-align:center;color:var(--text-tertiary)">No data</td></tr>'}</tbody>
          </table>
        </div>

        <div class="pae-card">
          <div class="pae-card-header">
            <span class="pae-card-title">Top Holdings</span>
          </div>
          <table class="pae-table">
            <thead><tr><th>Symbol</th><th>Name</th><th>Value</th><th>Weight</th><th>Yield</th><th>P&L</th></tr></thead>
            <tbody>${holdingRows || '<tr><td colspan="6" style="text-align:center;color:var(--text-tertiary)">No holdings</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;
  }

  /** Render the dashboard into the shadow root, choosing the loading, error, empty or data view from the current state. */
  private render(): void {
    let content: string;

    if (this.loading) {
      content = this.renderLoading();
    } else if (this.error) {
      content = this.renderError();
    } else if (!this.data || this.data.summary.holding_count === 0) {
      content = this.renderEmpty();
    } else {
      content = this.renderDashboard();
    }

    this.shadow.innerHTML = `
      <link rel="stylesheet" href="styles/tokens.css">
      <link rel="stylesheet" href="styles/components.css">
      <link rel="stylesheet" href="styles/themes.css">
      <div>${content}</div>
    `;
  }
}

customElements.define('pae-dashboard', PaeDashboard);

export {}; // make this a module so top-level names (API_BASE) don't collide across components
