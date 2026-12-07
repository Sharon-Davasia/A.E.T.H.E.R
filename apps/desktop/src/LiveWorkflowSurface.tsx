import React from 'react';
import type { ExactPreview } from '../shared/review';
import type { LiveReceiptState, PerFileExecutionReceipt, WorkflowStep } from '../shared/live';

/**
 * FI-02 user-operable workflow surface.
 *
 * The renderer only *requests operations* and displays bounded summaries.
 * Authorization-essential information is shown again in the main-controlled
 * trusted approval window; nothing here can approve, sign, or choose an identity.
 */
export interface WorkflowView {
  projectAlias: string | null;
  fileName: string | null;
  fileText: string | null;
  preview: ExactPreview | null;
  proposalOnly: boolean;
  message: string | null;
  searchMatches: string[] | null;
  openMessage: string | null;
}

export function LiveWorkflowSurface(props: {
  view: WorkflowView;
  busy: boolean;
  proposalBusy: boolean;
  onCancelCodingProposal: () => void;
  receipt: LiveReceiptState | null;
  codingReceipts: readonly PerFileExecutionReceipt[];
  onSelectProject: () => void;
  onOpenFile: (relativePath: string) => void;
  onSearch: (query: string) => void;
  onOpenFolder: () => void;
  onProposeCodingGoal: (goal: string) => void;
  onPrepareEdit: (find: string, replace: string) => void;
  onApprove: () => void;
  onShowReceipt: (receiptId: string) => void;
  onPrepareUndo: (receiptId: string) => void;
}): React.JSX.Element {
  const [relativePath, setRelativePath] = React.useState('');
  const [query, setQuery] = React.useState('');
  const [goal, setGoal] = React.useState('');
  const [find, setFind] = React.useState('');
  const [replace, setReplace] = React.useState('');
  const [receiptId, setReceiptId] = React.useState('');
  const { view } = props;
  return (
    <section aria-label="Project workflow">
      <h2>Project workflow</h2>
      <p>
        Register a project directory (confirmed in a native dialog), open a
        file, prepare an exact edit, approve it in the native confirmation,
        then inspect the receipt or plan an undo from it.
      </p>
      <button type="button" onClick={props.onSelectProject} disabled={props.busy}>
        Choose project directory…
      </button>
      {view.projectAlias && <p role="status">Project: {view.projectAlias}</p>}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          props.onOpenFile(relativePath);
        }}
      >
        <label>
          File within project{' '}
          <input value={relativePath} onChange={(event) => setRelativePath(event.target.value)} />
        </label>
        <button type="submit" disabled={props.busy || !view.projectAlias}>
          Open file
        </button>
      </form>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          props.onSearch(query);
        }}
      >
        <label>
          Search project{' '}
          <input value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
        <button type="submit" disabled={props.busy || !view.projectAlias}>
          Search
        </button>
        <button type="button" disabled={props.busy || !view.projectAlias} onClick={props.onOpenFolder}>
          Open project folder
        </button>
      </form>
      {view.searchMatches && (
        <ul aria-label="Search results">
          {view.searchMatches.map((match) => (
            <li key={match}>{match}</li>
          ))}
        </ul>
      )}
      {view.openMessage && <p role="status">{view.openMessage}</p>}
      {view.fileText !== null && (
        <pre aria-label="Opened file contents">{view.fileText}</pre>
      )}
      <form onSubmit={(event) => { event.preventDefault(); props.onProposeCodingGoal(goal); }}>
        <label>
          Local coding goal{' '}
          <input value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={2000} />
        </label>
        <button type="submit" disabled={props.busy || !goal.trim()}>
          Propose exact patch with local model…
        </button>
        {props.proposalBusy && (
          <button type="button" onClick={props.onCancelCodingProposal}>
            Cancel proposal and wait for backend settlement
          </button>
        )}
      </form>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          props.onPrepareEdit(find, replace);
        }}
      >
        <label>
          Find <input value={find} onChange={(event) => setFind(event.target.value)} />
        </label>
        <label>
          Replace with{' '}
          <input value={replace} onChange={(event) => setReplace(event.target.value)} />
        </label>
        <button type="submit" disabled={props.busy || view.fileText === null}>
          Prepare exact edit
        </button>
      </form>
      {view.preview && (
        <div>
          <p role="status">
            Exact preview ready: plan {view.preview.planHash.slice(0, 16)}… revision{' '}
            {String(view.preview.planRevision)} · recovery {view.preview.recoveryClass}
          </p>
          {view.proposalOnly ? (
            <>
              <p role="status">Coding proposal preview only. Production mutation is disabled; no file has been changed.</p>
              <div aria-label="Exact coding proposal diff">
                {view.preview.fullDiffAvailable ? view.preview.fullDiff.map((change) => {
                  const resource = view.preview?.resources.find((item) => item.resourceId === change.resourceId);
                  return (
                    <section key={change.resourceId}>
                      <h3>{resource?.displayName ?? change.resourceId}</h3>
                      <pre aria-label={`Exact diff for ${resource?.displayName ?? change.resourceId}`}>{change.unifiedDiff}</pre>
                    </section>
                  );
                }) : <p role="status">The complete exact diff is unavailable; this proposal cannot be reviewed.</p>}
              </div>
            </>
          ) : (
            <button type="button" onClick={props.onApprove} disabled={props.busy}>
              Approve &amp; execute in trusted approval window…
            </button>
          )}
        </div>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          props.onShowReceipt(receiptId);
        }}
      >
        <label>
          Receipt ID{' '}
          <input value={receiptId} onChange={(event) => setReceiptId(event.target.value)} />
        </label>
        <button type="submit" disabled={props.busy}>
          Show receipt
        </button>
        <button
          type="button"
          disabled={props.busy || !receiptId}
          onClick={() => props.onPrepareUndo(receiptId)}
        >
          Prepare undo from receipt
        </button>
      </form>
      {props.receipt?.status === 'ready' && (
        <p role="status">
          Receipt {props.receipt.receipt.receiptId}: {props.receipt.receipt.status} ·{' '}
          {props.receipt.receipt.capabilityId} · verified{' '}
          {props.receipt.receipt.verified ? 'yes' : 'no'}
        </p>
      )}
      {props.receipt?.status === 'unavailable' && (
        <p role="status">Receipt unavailable ({props.receipt.message}).</p>
      )}
      {props.codingReceipts.length > 0 && (
        <section aria-label="Per-file coding receipts">
          <h3>Per-file outcomes</h3>
          <ul>
            {props.codingReceipts.map((item) => (
              <li key={item.receiptId}>
                {item.resourceId} · {item.status} · receipt {item.receiptId}{' '}
                {item.status === 'SUCCEEDED' && (
                  <button type="button" disabled={props.busy} onClick={() => props.onPrepareUndo(item.receiptId)}>
                    Prepare separate Undo…
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {view.message && <p role="status">{view.message}</p>}
    </section>
  );
}

export function stepMessage<T>(step: WorkflowStep<T>, ready: string): string {
  return step.status === 'ready' ? ready : `Unavailable (${step.reason}). Nothing was executed.`;
}
