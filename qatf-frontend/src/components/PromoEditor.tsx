import { useEffect, useRef, useState } from "react";
import { putPromo } from "../api/client";
import { RUNNING_STATES } from "../api/types";
import type { JobResponse, PromoPlanModel, PromoTexts } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { problemText } from "../lib/display";
import { accentNotIn } from "../lib/emphasis";
import { formatSeconds } from "../lib/format";
import {
  MAX_PIECES, TEXT_LIMITS, adoptPlan, blankPiece, draftOf, labelBad, movePiece, pieceIssue,
  promoDirty, promoForWire, promoLength, promoSpeechSeconds, retime, saveProblem, setBeat,
  tooLongTexts,
} from "../lib/promo";
import type { DraftPiece, PromoDraft } from "../lib/promo";
import { Icon } from "./Icon";
import "./PromoEditor.css";
import { TimeField } from "./TimeField";
import { useToast } from "./Toasts";

interface Props {
  job: JobResponse;
  plan: PromoPlanModel;
  onSaved: () => Promise<void>;
  /** The page decides whether the promo can be made, and that depends on edits
   * that are not saved yet. */
  onDraft: (draft: PromoDraft) => void;
}

/** The promo's plan: its pieces in playing order, and every text drawn on it.
 *
 * Times typed here are guesses, like a clip's. The server cuts each piece on the
 * words nearest to them, and its answer replaces the draft. */
export function PromoEditor({ job, plan, onSaved, onDraft }: Props) {
  const { t } = useI18n();
  const p = t.promo;
  const { push } = useToast();
  // Ids only have to differ, so a counter that never goes back is enough.
  const nextId = useRef(0);
  const seed = (from: PromoPlanModel): PromoDraft => {
    const first = nextId.current;
    nextId.current += from.pieces.length;
    return draftOf(from, first);
  };

  const [draft, setDraft] = useState<PromoDraft>(() => seed(plan));
  const [saving, setSaving] = useState(false);
  const [snapped, setSnapped] = useState(false);

  // Words the spelling pass corrected after the plan first showed.
  const known = useRef(plan);
  useEffect(() => {
    const before = known.current;
    known.current = plan;
    const first = nextId.current;
    nextId.current += plan.pieces.length;
    setDraft((current) => adoptPlan(current, before, plan, first));
  }, [plan]);

  useEffect(() => onDraft(draft), [draft, onDraft]);

  // Moving a card takes the keyboard's place away from the button that moved it,
  // and a deleted card takes it along. Put it back where the next press belongs.
  const focusNext = useRef<string[]>([]);
  useEffect(() => {
    const wanted = focusNext.current;
    focusNext.current = [];
    for (const id of wanted) {
      const el = document.getElementById(id) as HTMLButtonElement | HTMLInputElement | null;
      if (el && !el.disabled) {
        el.focus();
        return;
      }
    }
  }, [draft]);

  const editable = !RUNNING_STATES.has(job.state) && !saving;
  const { pieces } = draft;
  const unsaved = promoDirty(plan, draft);
  const tooLong = tooLongTexts(draft);
  const blocked = saveProblem(draft) !== null;
  const seconds = promoSpeechSeconds(pieces);
  const length = pieces.length > 0 ? promoLength(seconds, job.options.promo_seconds) : null;

  // Any edit makes "these are the times the promo will use" untrue.
  const edit = (change: (current: PromoDraft) => PromoDraft) => {
    setSnapped(false);
    setDraft(change);
  };
  const editPieces = (change: (current: DraftPiece[]) => DraftPiece[]) =>
    edit((current) => ({ ...current, pieces: change(current.pieces) }));

  const move = (index: number, delta: 1 | -1) => {
    const id = pieces[index].id;
    focusNext.current = delta < 0 ? [`piece-${id}-up`, `piece-${id}-down`]
      : [`piece-${id}-down`, `piece-${id}-up`];
    editPieces((current) => movePiece(current, index, index + delta));
  };
  const remove = (index: number) => {
    const beside = pieces[index + 1] ?? pieces[index - 1];
    focusNext.current = beside ? [`piece-${beside.id}-remove`] : ["piece-add"];
    editPieces((current) => current.filter((_, i) => i !== index));
  };
  const add = () => {
    const id = nextId.current++;
    focusNext.current = [`piece-${id}-start`];
    editPieces((current) => [...current, blankPiece(id)]);
  };
  const undo = () => {
    setSnapped(false);
    setDraft(seed(plan));
  };

  async function save() {
    const problem = saveProblem(draft);
    if (problem) {
      push(problem.kind === "reversed" ? p.toastReversed(problem.piece)
        : problem.kind === "tooMany" ? p.addFull : p.toastText);
      return;
    }
    setSaving(true);
    try {
      setDraft(seed(await putPromo(job.id, promoForWire(draft))));
      setSnapped(true);
      push(p.toastSaved, "ok");
      await onSaved();
    } catch (exc) {
      push(problemText(exc, t));
    } finally {
      setSaving(false);
    }
  }

  function text(key: keyof PromoTexts, label: string, extra: {
    help?: string; wants?: string | false; warn?: string | false; ltr?: boolean;
  } = {}) {
    const id = `promo-${key}`;
    const error =
      key === "length_label" ? (labelBad(draft.length_label) ? p.labelBad : null)
      : tooLong.includes(key) ? p.tooLongText(TEXT_LIMITS[key]) : null;
    const said = [error && `${id}-err`, extra.warn && `${id}-warn`, extra.help && `${id}-help`]
      .filter(Boolean).join(" ");
    return (
      <div className="field">
        <label className="field-label" htmlFor={id}>{label}</label>
        <input id={id} value={draft[key]} dir={extra.ltr ? "ltr" : "auto"} autoComplete="off"
          disabled={!editable} aria-invalid={error !== null} aria-describedby={said || undefined}
          onChange={(e) => {
            const value = e.target.value;
            edit((current) => ({ ...current, [key]: value }));
          }} />
        {error && <div className="field-error" id={`${id}-err`} role="alert">{error}</div>}
        {extra.warn && (
          <p className="piece-issue" id={`${id}-warn`}><Icon name="alert" size={16} /><span>{extra.warn}</span></p>
        )}
        {extra.help && <div className="field-help" id={`${id}-help`}>{extra.help}</div>}
      </div>
    );
  }

  return (
    <section className="promo-plan" aria-labelledby="promo-plan-title">
      <h2 className="promo-plan-title" id="promo-plan-title">
        {pieces.length > 0 ? p.planTitle(pieces.length) : p.noPieces}
      </h2>
      <p className="promo-plan-sub">{p.planSub}</p>

      {RUNNING_STATES.has(job.state) && (
        <div className="banner banner-warn"><Icon name="clock" /><span>{p.locked}</span></div>
      )}
      {snapped && (
        <div className="banner banner-info" role="status"><Icon name="check" /><span>{p.snapped}</span></div>
      )}

      <ol className="pieces">
        {pieces.map((piece, i) => {
          const n = i + 1;
          const id = `piece-${piece.id}`;
          const issue = pieceIssue(pieces, i);
          const { start, end } = piece;
          const placed = start !== null && end !== null;
          return (
            <li className="piece" key={piece.id} aria-label={p.pieceAria(n)}>
              <div className="piece-head">
                {/* The number the server uses when it names a piece. */}
                <span className="piece-num mono" aria-hidden="true">{String(n).padStart(2, "0")}</span>
                <span className="piece-role">{p.roles[piece.role]}</span>
                <div className="piece-actions">
                  <button type="button" className="btn btn-icon" id={`${id}-up`}
                    disabled={!editable || i === 0} aria-label={p.up(n)} title={p.up(n)}
                    onClick={() => move(i, -1)}><Icon name="arrowUp" size={16} /></button>
                  <button type="button" className="btn btn-icon" id={`${id}-down`}
                    disabled={!editable || i === pieces.length - 1} aria-label={p.down(n)} title={p.down(n)}
                    onClick={() => move(i, 1)}><Icon name="arrowDown" size={16} /></button>
                  <button type="button" className="btn btn-icon btn-danger" id={`${id}-remove`}
                    disabled={!editable} aria-label={p.remove(n)} title={p.remove(n)}
                    onClick={() => remove(i)}><Icon name="trash" size={16} /></button>
                </div>
              </div>

              {placed && piece.text && <p className="piece-words" dir="auto">{piece.text}</p>}
              {placed && piece.text === null && <p className="piece-later">{p.wordsLater}</p>}
              {!placed && piece.quote && (
                <div>
                  <p className="piece-later">{p.lookedFor}</p>
                  <p className="piece-words is-lost" dir="auto">{piece.quote}</p>
                </div>
              )}

              <div className="piece-times">
                <TimeField id={`${id}-start`} label={t.plan.start} ariaLabel={p.startAria(n)}
                  value={start} disabled={!editable} badText={t.plan.timeBad}
                  onChange={(value) => editPieces((current) =>
                    current.map((x) => (x.id === piece.id ? retime(x, { start: value }) : x)))} />
                <TimeField id={`${id}-end`} label={t.plan.end} ariaLabel={p.endAria(n)}
                  value={end} disabled={!editable} badText={t.plan.timeBad}
                  onChange={(value) => editPieces((current) =>
                    current.map((x) => (x.id === piece.id ? retime(x, { end: value }) : x)))} />
                {placed && end >= start && (
                  <div>
                    <span className="field-label">{t.plan.length}</span>
                    <span className="piece-length mono" dir="ltr">{formatSeconds(end - start)}</span>
                  </div>
                )}
                <label className="piece-beat" htmlFor={`${id}-beat`}>
                  <input id={`${id}-beat`} type="radio" name="promo-beat" checked={piece.beat}
                    disabled={!editable} aria-label={p.beatAria(n)}
                    onChange={() => editPieces((current) => setBeat(current, i))} />
                  {p.beat}
                </label>
              </div>

              {issue && (
                <p className={issue === "reversed" ? "piece-issue is-error" : "piece-issue"}>
                  <Icon name="alert" size={16} />
                  <span>{p.issues[issue]}</span>
                </p>
              )}
            </li>
          );
        })}
      </ol>

      <div className="piece-foot">
        <button type="button" className="btn" id="piece-add"
          disabled={!editable || pieces.length >= MAX_PIECES} onClick={add}>
          <Icon name="plus" size={16} />
          {p.add}
        </button>
        {pieces.length >= MAX_PIECES && <span className="field-help">{p.addFull}</span>}
        {pieces.length > 0 && (
          <div className="piece-nobeat">
            <label className="piece-beat" htmlFor="promo-beat-none">
              <input id="promo-beat-none" type="radio" name="promo-beat"
                checked={!pieces.some((piece) => piece.beat)} disabled={!editable}
                onChange={() => editPieces((current) => setBeat(current, -1))} />
              {p.beatNone}
            </label>
            <span className="field-help">{p.beatHelp}</span>
          </div>
        )}
      </div>

      <h3 className="promo-texts-title">{p.textsTitle}</h3>
      <div className="promo-texts">
        <section className="fieldset">
          <h4 className="fieldset-title">{p.topTitle}</h4>
          {text("hook", p.hook, { help: p.hookHelp })}
          {text("hook_accent", p.hookAccent,
            { warn: accentNotIn(draft.hook, draft.hook_accent) && p.accentMissing })}
          {text("badge", p.badge, { help: p.badgeHelp, warn: !draft.badge.trim() && p.needed })}
        </section>
        <section className="fieldset">
          <h4 className="fieldset-title">{p.endTitle}</h4>
          {text("cta", p.cta, { warn: !draft.cta.trim() && p.needed })}
          {text("cta_accent", p.ctaAccent,
            { warn: accentNotIn(draft.cta, draft.cta_accent) && p.accentMissing })}
          {text("episode_title", p.endVideoTitle)}
          {text("length_label", p.label, { help: p.labelHelp, ltr: true })}
        </section>
      </div>

      <div className="sticky-bar">
        <div className={blocked ? "sticky-bar-status is-error" : "sticky-bar-status"}>
          <span className="status-dot" aria-hidden="true" />
          <span>
            {pieces.length > 0 ? p.total(pieces.length, formatSeconds(seconds)) : p.noPieces}
            {length && p[length](job.options.promo_seconds)}
            {unsaved && t.plan.statusUnsaved}
          </span>
        </div>
        <div className="sticky-bar-actions">
          <button type="button" className="btn btn-ghost" disabled={!editable || !unsaved} onClick={undo}>
            {t.plan.undo}
          </button>
          <button type="button" className="btn btn-primary" disabled={!editable || !unsaved} onClick={save}>
            {saving ? t.common.saving : p.save}
          </button>
        </div>
      </div>
    </section>
  );
}
