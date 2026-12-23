import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Plug, RefreshCw, ShieldAlert, X } from 'lucide-react';
import { cockpitApi, type RemoteLabTestResult } from './cockpitApi';

interface ConnectLabModalProps {
  open: boolean;
  currentLabStatus?: string | null;
  onClose: () => void;
  onSaved: (summary: string) => void;
}

export function ConnectLabModal(props: ConnectLabModalProps) {
  // Closing discards edited credentials and any pending test verdict.
  return props.open ? <ConnectLabForm {...props} /> : null;
}

function normalizeLabUrl(url: string) {
  return url.trim().replace(/\/+$/, '');
}

function ConnectLabForm({ currentLabStatus, onClose, onSaved }: ConnectLabModalProps) {
  const [labUrl, setLabUrl] = useState('');
  const [token, setToken] = useState('');
  const [configuredTokenUrl, setConfiguredTokenUrl] = useState('');
  const endpoint = normalizeLabUrl(labUrl);
  const hasExistingToken = Boolean(configuredTokenUrl) && endpoint === configuredTokenUrl;
  const [modelEndpoint, setModelEndpoint] = useState('');
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testResult, setTestResult] = useState<RemoteLabTestResult | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const userEditedUrlRef = useRef(false);
  const userEditedModelRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    void cockpitApi
      .getRemoteLabConfig()
      .then((cfg) => {
        if (cancelled) return;
        if (!userEditedUrlRef.current) setLabUrl(cfg.lab_url || '');
        setConfiguredTokenUrl(cfg.has_token ? normalizeLabUrl(cfg.lab_url || '') : '');
        if (!userEditedModelRef.current) setModelEndpoint(cfg.model_endpoint || '');
      })
      .catch(() => {
        // Keep current fields if config endpoint is unavailable
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleTest = async () => {
    setTesting(true);
    setSaveError(null);
    setTestResult(null);
    try {
      const res = await cockpitApi.testRemoteLabConnection({
        lab_url: endpoint,
        ...(token.trim() ? { token: token.trim() } : {}),
        ...(modelEndpoint.trim() ? { model_endpoint: modelEndpoint.trim() } : {}),
      });
      setTestResult(res);
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const res = await cockpitApi.saveRemoteLabConfig({
        lab_url: endpoint,
        ...(token.trim() ? { token: token.trim() } : {}),
        ...(modelEndpoint.trim() ? { model_endpoint: modelEndpoint.trim() } : {}),
      });
      if (!res.ok) {
        setSaveError(res.detail || 'Could not save remote Lab settings.');
        return;
      }
      setToken('');
      onSaved(`Lab settings saved (${res.config?.lab_url || labUrl.trim()})`);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="ck-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="connect-lab-modal-title"
      data-testid="connect-lab-modal"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(15, 23, 42, 0.56)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 1200,
        padding: 16,
      }}
    >
      <div
        className="ck-card"
        style={{
          width: '100%',
          maxWidth: 520,
          padding: 20,
          boxShadow: '0 24px 64px rgba(15, 23, 42, 0.35)',
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Plug size={16} style={{ color: '#2563eb' }} aria-hidden />
            <h2 id="connect-lab-modal-title" style={{ margin: 0, fontSize: 15, fontWeight: 800, color: '#0f172a' }}>
              Connect Remote Lab &amp; Model Endpoint
            </h2>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span className="ck-pill ck-pill-muted" data-testid="factory-runs-configured-lab-health">
              {currentLabStatus === 'live' ? 'Saved host reachable' : 'Saved host unavailable'}
            </span>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close Connect Lab modal"
              data-testid="connect-lab-close-btn"
              style={{
                border: '1px solid #cbd5e1',
                background: '#fff',
                borderRadius: 6,
                padding: 4,
                cursor: 'pointer',
                display: 'inline-flex',
                color: '#475569',
              }}
            >
              <X size={14} aria-hidden />
            </button>
          </div>
        </div>

        <p
          style={{ margin: 0, fontSize: 12, color: 'var(--ck-muted)', lineHeight: 1.5 }}
          data-testid="factory-runs-connect-lab-guidance"
        >
          Test queue access on a Lab Manager or mailbox. A token entered here is kept in memory for this Cockpit server
          session.
        </p>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11.5, fontWeight: 700, color: '#0f172a' }}>
            <span>Target Lab URL</span>
            <input
              type="url"
              value={labUrl}
              disabled={testing || saving}
              onChange={(e) => {
                userEditedUrlRef.current = true;
                setTestResult(null);
                if (normalizeLabUrl(e.target.value) !== endpoint) setToken('');
                setLabUrl(e.target.value);
              }}
              placeholder="http://100.95.174.50:19225"
              data-testid="connect-lab-url-input"
              className="ck-mono"
              style={{
                padding: '8px 10px',
                borderRadius: 7,
                border: '1px solid #cbd5e1',
                fontSize: 12,
                color: '#0f172a',
              }}
            />
          </label>

          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11.5, fontWeight: 700, color: '#0f172a' }}>
            <span>
              Factory Bearer Token{' '}
              {hasExistingToken && <span style={{ fontWeight: 500, color: '#059669' }}>· token configured</span>}
            </span>
            <input
              type="password"
              value={token}
              disabled={testing || saving}
              onChange={(e) => {
                setTestResult(null);
                setToken(e.target.value);
              }}
              placeholder={hasExistingToken ? 'Leave blank to keep existing token' : 'Enter the Factory token for this Lab'}
              data-testid="connect-lab-token-input"
              className="ck-mono"
              autoComplete="off"
              style={{
                padding: '8px 10px',
                borderRadius: 7,
                border: '1px solid #cbd5e1',
                fontSize: 12,
                color: '#0f172a',
              }}
            />
          </label>

          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11.5, fontWeight: 700, color: '#0f172a' }}>
            <span>Model / Reviewer Endpoint (optional)</span>
            <input
              type="url"
              value={modelEndpoint}
              disabled={testing || saving}
              onChange={(e) => {
                userEditedModelRef.current = true;
                setTestResult(null);
                setModelEndpoint(e.target.value);
              }}
              placeholder="http://127.0.0.1:18768/v1"
              data-testid="connect-lab-model-url-input"
              className="ck-mono"
              style={{
                padding: '8px 10px',
                borderRadius: 7,
                border: '1px solid #cbd5e1',
                fontSize: 12,
                color: '#0f172a',
              }}
            />
          </label>
        </div>

        {testResult && (
          <div
            role={testResult.ok ? 'status' : 'alert'}
            data-testid="connect-lab-status-banner"
            style={{
              padding: '10px 12px',
              borderRadius: 8,
              border: `1px solid ${testResult.ok ? '#86efac' : '#fca5a5'}`,
              background: testResult.ok ? '#f0fdf4' : '#fef2f2',
              color: testResult.ok ? '#166534' : '#991b1b',
              fontSize: 12,
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 700 }}>
              {testResult.ok ? <CheckCircle2 size={14} aria-hidden /> : <ShieldAlert size={14} aria-hidden />}
              <span>{testResult.ok ? testResult.summary || 'Connected' : testResult.error || 'Connection failed'}</span>
            </div>
            {testResult.ok && typeof testResult.latency_ms === 'number' && (
              <div className="ck-mono" style={{ fontSize: 10.5, color: '#15803d' }}>
                Latency {testResult.latency_ms.toFixed(0)} ms
                {typeof testResult.targets_count === 'number' && testResult.targets_count > 0
                  ? ` · ${testResult.targets_count} target(s) discovered`
                  : ''}
              </div>
            )}
            {testResult.model_endpoint_status && (
              <div
                style={{
                  fontSize: 11,
                  color: testResult.model_endpoint_status.ok ? '#15803d' : '#b45309',
                  marginTop: 2,
                }}
              >
                Model endpoint:{' '}
                {testResult.model_endpoint_status.ok
                  ? testResult.model_endpoint_status.summary
                  : testResult.model_endpoint_status.error}
              </div>
            )}
          </div>
        )}

        {saveError && (
          <div
            role="alert"
            data-testid="connect-lab-save-error"
            style={{
              padding: '9px 12px',
              borderRadius: 8,
              border: '1px solid #fca5a5',
              background: '#fef2f2',
              color: '#991b1b',
              fontSize: 11.8,
              fontWeight: 600,
            }}
          >
            {saveError}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 2 }}>
          <button
            type="button"
            className="ck-btn ck-btn-ghost"
            disabled={testing || saving}
            onClick={() => void handleTest()}
            data-testid="connect-lab-test-btn"
          >
            <RefreshCw size={12} aria-hidden />
            <span>{testing ? 'Testing…' : 'Test Connection'}</span>
          </button>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="ck-btn ck-btn-ghost" onClick={onClose}>
              Cancel
            </button>
            <button
              type="button"
              className="ck-btn ck-btn-l1"
              disabled={saving || testing || !labUrl.trim()}
              onClick={() => void handleSave()}
              data-testid="connect-lab-save-btn"
            >
              <span>{saving ? 'Saving…' : 'Save settings'}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
