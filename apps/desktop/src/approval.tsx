import React from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import { eofLabel, type ApprovalWindowView } from '../shared/approval-modal';
import { createApprovalInteraction, type ApprovalInteraction } from './approval-controller';

/**
 * Trusted approval modal surface (dedicated window, main-controlled).
 *
 * Renders the complete authoritative content the main process sent:
 * canonical affected paths and the plan hash in full (wrapping, never
 * elided), every diff line untruncated with explicit CRLF badges and
 * explicit original/replacement EOF statements, in scrollable regions
 * with visible Cancel / Approve controls. Approve stays disabled
 * until the explicit review acknowledgement is checked. This surface
 * can only report a decision — it holds no signing authority.
 */

declare global {
  interface Window {
    aetherApproval: {
      getSummary: () => Promise<ApprovalWindowView>;
      reportRendered: (stats: RenderedStats, renderedReview?: string) => Promise<boolean>;
      decide: (decision: {
        approvalToken: string;
        decision: 'approve' | 'cancel';
        reviewAcknowledged: boolean;
        renderedStats: RenderedStats;
      }) => Promise<boolean>;
    };
  }
}

type RenderedStats = ApprovalWindowView['contentStats'];

/**
 * Measure what was actually rendered into this document — rendered
 * diff-line rows, rendered diff-text characters, rendered affected
 * paths — rather than echoing the view model's expected stats back.
 * This is a rendered-content measurement, not proof of human
 * visibility; the explicit acknowledgement remains the human step.
 */
function measureRenderedContent(renderedReview: string | undefined): RenderedStats {
  const lines = document.querySelectorAll('[data-diff-line]');
  let diffTextCharCount = renderedReview?.length ?? 0;
  lines.forEach((row) => {
    diffTextCharCount += row.querySelector('[data-diff-text]')?.textContent?.length ?? 0;
  });
  return {
    diffLineCount: lines.length,
    diffTextCharCount,
    affectedPathCount: document.querySelectorAll('[data-affected-path]').length,
  };
}

function ApprovalApp(): React.JSX.Element {
  const [view, setView] = React.useState<ApprovalWindowView | null>(null);
  const [failed, setFailed] = React.useState(false);
  const [acknowledged, setAcknowledged] = React.useState(false);
  const [decided, setDecided] = React.useState(false);
  const [renderConfirmed, setRenderConfirmed] = React.useState(false);
  const [measured, setMeasured] = React.useState<RenderedStats | null>(null);
  const cancelRef = React.useRef<HTMLButtonElement>(null);
  // Stable interaction controller: created once, fed the latest state
  // every render. Keyboard handlers registered once therefore never
  // act on a stale closure.
  const interactionRef = React.useRef<ApprovalInteraction | null>(null);
  if (interactionRef.current === null) {
    interactionRef.current = createApprovalInteraction(
      (decision) => { void window.aetherApproval.decide(decision).catch(() => undefined); },
      () => window.close(),
    );
  }
  const interaction = interactionRef.current;

  React.useEffect(() => {
    interaction.update({ view, acknowledged, measured, renderConfirmed });
  });

  React.useEffect(() => {
    let active = true;
    void window.aetherApproval.getSummary()
      .then((summary) => { if (active) setView(summary); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, []);

  // Measure the rendered DOM after paint and report the measurement;
  // main confirms it against what it sent. Approve stays disabled
  // until that rendering acknowledgement succeeds.
  React.useEffect(() => {
    if (!view) return;
    let active = true;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (!active) return;
        const renderedReview = document.querySelector('[data-repository-review]')?.textContent ?? undefined;
        const stats = measureRenderedContent(renderedReview);
        setMeasured(stats);
        void window.aetherApproval.reportRendered(stats, renderedReview)
          .then((confirmed) => { if (active) setRenderConfirmed(confirmed); })
          .catch(() => undefined);
      });
    });
    cancelRef.current?.focus();
    return () => { active = false; };
  }, [view]);

  const cancel = (): void => {
    interaction.cancel();
    if (interaction.isDecided()) setDecided(true);
  };
  const approve = (): void => {
    interaction.approve();
    if (interaction.isDecided()) setDecided(true);
  };

  // Escape cancels in every state — before rendering completes, after
  // rendering, before or after acknowledgement — via the stable
  // controller (registered once; complete current state via update).
  React.useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') cancel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (failed) {
    return (
      <main className="approval-shell" role="dialog" aria-modal="true" aria-labelledby="approval-title">
        <h1 id="approval-title">Approve exact action</h1>
        <p role="alert">The exact preview could not be loaded completely, so approval is unavailable. Nothing was signed.</p>
      </main>
    );
  }
  if (!view) {
    return (
      <main className="approval-shell" role="dialog" aria-modal="true" aria-labelledby="approval-title">
        <h1 id="approval-title">Approve exact action</h1>
        <p role="status">Loading the complete exact preview…</p>
      </main>
    );
  }

  if ('reviewText' in view) {
    const title = { git: 'Review Git context', sources: 'Review selected source', editor: 'Review editor disclosure' }[view.purpose];
    return (
      <main className="approval-shell" role="dialog" aria-modal="true" aria-labelledby="approval-title">
        <header className="approval-header">
          <h1 id="approval-title">{title}</h1>
          <p>Approve this bounded disclosure for local coding assistance?</p>
          {view.reviewSha256 && <p>Review SHA-256: <code className="approval-hash">{view.reviewSha256}</code></p>}
        </header>
        <section className="approval-scroll" aria-label="Complete disclosure scope" tabIndex={0}>
          <ul>{view.paths.map((path) => <li key={path} data-affected-path><code className="approval-hash">{path}</code></li>)}</ul>
          <pre className="approval-repository-text" data-repository-review>{view.reviewText}</pre>
        </section>
        <footer className="approval-footer">
          <label className="approval-ack">
            <input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} />
            I reviewed the complete scope above and consent to this local disclosure.
          </label>
          <div className="approval-actions">
            <button type="button" ref={cancelRef} onClick={cancel} disabled={decided}>Cancel</button>
            <button type="button" onClick={approve} disabled={decided || !acknowledged || !renderConfirmed}>Authorize disclosure</button>
          </div>
        </footer>
      </main>
    );
  }

  return (
    <main className="approval-shell" role="dialog" aria-modal="true" aria-labelledby="approval-title">
      <header className="approval-header">
        <h1 id="approval-title">Approve exact action</h1>
        <p>{view.actionIntent}</p>
        <p>{view.explanation}</p>
        <dl className="approval-fields">
          <div>
            <dt>Plan (revision {String(view.planRevision)})</dt>
            <dd><code className="approval-hash">{view.planHash}</code></dd>
          </div>
          <div>
            <dt>Preview digest</dt>
            <dd><code className="approval-hash">{view.previewDigest}</code></dd>
          </div>
          <div>
            <dt>Proposed effect</dt>
            <dd>{view.proposedEffect}</dd>
          </div>
          <div>
            <dt>Recovery · risk</dt>
            <dd>{view.recoveryClass} · {view.riskClassification}</dd>
          </div>
        </dl>
      </header>

      <div className="approval-scroll">
      <section aria-labelledby="approval-paths-title" className="approval-section">
        <h2 id="approval-paths-title">Affected paths (complete)</h2>
        {view.affectedPaths.map((path) => (
          <p key={path} className="approval-path" data-affected-path><code>{path}</code></p>
        ))}
        {view.resources.map((resource) => (
          <p key={resource.resourceId} className="approval-resource">
            {resource.displayName} [{resource.resourceId}] · expected version{' '}
            <code className="approval-hash">{resource.expectedVersion}</code> · operations{' '}
            {resource.operations.join(', ')}
          </p>
        ))}
      </section>

        {view.diffs.map((diff) => (
          <section key={diff.resourceId} aria-label={`Exact diff for ${diff.displayName}`} className="approval-section">
            <h2>Exact diff — {diff.displayName}</h2>
            <p className="approval-eof" role="note">
              Line endings are shown explicitly: a <span className="crlf-badge">CRLF</span> badge marks a
              carriage-return + line-feed ending; unmarked lines end with LF only. End of file —
              original: {eofLabel(diff.eof.original)}; replacement: {eofLabel(diff.eof.replacement)}.
            </p>
            <div className="approval-diff" role="region" aria-label={`Diff lines for ${diff.displayName}`} tabIndex={0}>
              {diff.lines.map((line, index) => (
                <div key={index} className="approval-diff-line" data-diff-line>
                  <span className="approval-diff-number" aria-hidden="true">{String(index + 1)}</span>
                  <span className="approval-diff-text" data-diff-text>{line.text}</span>
                  {line.crlf && <span className="crlf-badge" aria-label="CRLF line ending">CRLF</span>}
                </div>
              ))}
            </div>
          </section>
        ))}

        <section aria-labelledby="approval-steps-title" className="approval-section">
          <h2 id="approval-steps-title">Steps, preconditions and risks</h2>
          <ul>
            {view.steps.map((step, index) => (
              <li key={index}>
                {step.capabilityId} · tier {String(step.riskTier)} · recovery {step.recoveryClass} ·
                arguments <code className="approval-hash">{step.argumentsSha256}</code> · expected state{' '}
                <code className="approval-hash">{step.expectedStateSha256}</code> · expected effect{' '}
                <code className="approval-hash">{step.expectedEffectSha256}</code>
              </li>
            ))}
          </ul>
          <h3>Preconditions</h3>
          <ul>{view.preconditions.map((item) => <li key={item}>{item}</li>)}</ul>
          <h3>External effects</h3>
          <ul>{view.externalEffects.map((item) => <li key={item}>{item}</li>)}</ul>
          <h3>Risks</h3>
          <ul>{view.risks.map((item) => <li key={item}>{item}</li>)}</ul>
          <h3>Verification</h3>
          <ul>{view.verificationStrategy.map((item) => <li key={item}>{item}</li>)}</ul>
        </section>
      </div>

      <footer className="approval-footer">
        <label className="approval-ack">
          <input
            type="checkbox"
            checked={acknowledged}
            onChange={(event) => setAcknowledged(event.target.checked)}
          />
          I have reviewed the complete affected paths, the exact diff (including line endings and
          end-of-file state), the steps, risks and recovery behaviour above. Approving signs a
          single-use authorization for exactly this preview and executes it immediately; any change
          to the plan or file invalidates it.
        </label>
        <div className="approval-actions">
          <button type="button" ref={cancelRef} onClick={cancel} disabled={decided}>
            Cancel
          </button>
          <button
            type="button"
            className="approval-approve"
            onClick={approve}
            disabled={decided || !acknowledged || !renderConfirmed}
            aria-disabled={decided || !acknowledged || !renderConfirmed}
          >
            Approve exact action
          </button>
        </div>
      </footer>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode><ApprovalApp /></React.StrictMode>,
);
