import { Component, type ErrorInfo, type ReactNode } from 'react';

interface CockpitErrorBoundaryProps {
  children: ReactNode;
  scope?: string;
  resetKeys?: readonly unknown[];
  compact?: boolean;
  onReset?: () => void;
  onNavigateHome?: () => void;
  homeLabel?: string;
}

interface CockpitErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

function keysChanged(prev?: readonly unknown[], next?: readonly unknown[]): boolean {
  if (!prev && !next) return false;
  if (!prev || !next || prev.length !== next.length) return true;
  for (let i = 0; i < prev.length; i += 1) {
    if (!Object.is(prev[i], next[i])) return true;
  }
  return false;
}

/**
 * Safely coerce any unknown backend payload (string, number, `{C, D, R}` shape,
 * FastAPI 422 validation detail array, or arbitrary object) into a plain string
 * that can never trigger React error #31 ("Objects are not valid as a React child").
 */
export function safeRenderText(value: unknown, fallback = ''): string {
  if (value === null || value === undefined) return fallback;
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : fallback;
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (Array.isArray(value)) {
    const parts = value
      .map((item) => {
        if (item && typeof item === 'object') {
          const rec = item as Record<string, unknown>;
          if (typeof rec.msg === 'string') {
            const loc = Array.isArray(rec.loc) ? rec.loc.filter((x) => x !== 'body').join('.') : '';
            return loc ? `${loc}: ${rec.msg}` : rec.msg;
          }
          if (typeof rec.message === 'string') return rec.message;
        }
        return safeRenderText(item, '');
      })
      .filter(Boolean);
    return parts.length > 0 ? parts.join('; ') : fallback;
  }
  if (typeof value === 'object') {
    const rec = value as Record<string, unknown>;
    if (
      typeof rec.C === 'number' &&
      typeof rec.D === 'number' &&
      typeof rec.R === 'number' &&
      Number.isFinite(rec.C) &&
      Number.isFinite(rec.D) &&
      Number.isFinite(rec.R)
    ) {
      return `${rec.C}×${rec.D}×${rec.R}`;
    }
    for (const key of ['message', 'detail', 'error', 'reason', 'summary', 'label', 'name', 'id']) {
      const candidate = rec[key];
      if (typeof candidate === 'string' && candidate.trim()) return candidate;
    }
    try {
      return JSON.stringify(value);
    } catch {
      return fallback;
    }
  }
  return String(value);
}

/**
 * Format an epoch seconds/milliseconds timestamp or ISO string without ever throwing
 * RangeError ("Invalid time value").
 */
export function safeIsoTimestamp(raw: unknown, fallback = '—'): string {
  if (raw === null || raw === undefined || raw === '') return fallback;
  let ms: number;
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw)) return fallback;
    ms = Math.abs(raw) < 1e12 ? raw * 1000 : raw;
  } else if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (!trimmed) return fallback;
    const asNum = Number(trimmed);
    if (Number.isFinite(asNum) && /^-?\d+(?:\.\d+)?$/.test(trimmed)) {
      ms = Math.abs(asNum) < 1e12 ? asNum * 1000 : asNum;
    } else {
      ms = Date.parse(trimmed);
    }
  } else {
    return fallback;
  }
  if (!Number.isFinite(ms)) return fallback;
  try {
    const dt = new Date(ms);
    if (Number.isNaN(dt.getTime())) return fallback;
    return dt.toISOString();
  } catch {
    return fallback;
  }
}

export class CockpitErrorBoundary extends Component<CockpitErrorBoundaryProps, CockpitErrorBoundaryState> {
  constructor(props: CockpitErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): CockpitErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[CockpitErrorBoundary:${this.props.scope ?? 'Cockpit'}] Render error:`, error, info);
  }

  componentDidUpdate(prevProps: CockpitErrorBoundaryProps) {
    if (this.state.hasError && keysChanged(prevProps.resetKeys, this.props.resetKeys)) {
      this.setState({ hasError: false, error: null });
    }
  }

  private handleRetry = () => {
    this.setState({ hasError: false, error: null });
    this.props.onReset?.();
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    const scopeLabel = this.props.scope || 'Cockpit panel';
    const message = safeRenderText(this.state.error?.message, 'Unexpected rendering error');

    if (this.props.compact) {
      return (
        <div
          className="ck-card"
          role="alert"
          data-testid="cockpit-error-boundary"
          style={{
            borderLeft: '4px solid #dc2626',
            background: '#fef2f2',
            color: '#7f1d1d',
            padding: '12px 14px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 10,
          }}
        >
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 12.5 }}>
              {scopeLabel} could not render
            </div>
            <div className="ck-mono" style={{ fontSize: 11, color: '#991b1b', marginTop: 2, wordBreak: 'break-word' }}>
              {message}
            </div>
          </div>
          <button
            type="button"
            className="ck-btn ck-btn-ghost"
            onClick={this.handleRetry}
            data-testid="cockpit-error-retry-btn"
            style={{ fontSize: 11.5, padding: '4px 10px' }}
          >
            Retry panel
          </button>
        </div>
      );
    }

    return (
      <div
        role="alert"
        data-testid="cockpit-error-boundary"
        style={{
          margin: '16px auto',
          maxWidth: 760,
          width: '100%',
          background: '#ffffff',
          border: '1px solid #fecaca',
          borderLeft: '4px solid #dc2626',
          borderRadius: 10,
          padding: '18px 20px',
          color: '#0f172a',
          boxShadow: '0 2px 8px rgba(15, 23, 42, 0.06)',
        }}
      >
        <div style={{ fontSize: 15, fontWeight: 800, color: '#991b1b', marginBottom: 6 }}>
          {scopeLabel} encountered a rendering error
        </div>
        <p style={{ margin: '0 0 10px', fontSize: 12.5, color: '#475569', lineHeight: 1.5 }}>
          Other Cockpit views remain usable. You can retry this view, switch tabs, or reload the page.
        </p>
        <pre
          className="ck-mono"
          style={{
            margin: '0 0 12px',
            padding: '10px 12px',
            background: '#fef2f2',
            border: '1px solid #fecaca',
            borderRadius: 6,
            fontSize: 11.5,
            color: '#991b1b',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            maxHeight: 160,
            overflow: 'auto',
          }}
        >
          {message}
        </pre>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="ck-btn ck-btn-l1"
            onClick={this.handleRetry}
            data-testid="cockpit-error-retry-btn"
            style={{ fontSize: 12, padding: '6px 12px' }}
          >
            Retry view
          </button>
          {this.props.onNavigateHome && (
            <button
              type="button"
              className="ck-btn ck-btn-ghost"
              onClick={() => {
                this.setState({ hasError: false, error: null });
                this.props.onNavigateHome?.();
              }}
              style={{ fontSize: 12, padding: '6px 12px' }}
            >
              {this.props.homeLabel ?? 'Back to Overview'}
            </button>
          )}
          <button
            type="button"
            className="ck-btn ck-btn-ghost"
            onClick={() => window.location.reload()}
            style={{ fontSize: 12, padding: '6px 12px' }}
          >
            Reload page
          </button>
        </div>
      </div>
    );
  }
}
