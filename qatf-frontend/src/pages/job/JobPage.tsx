import { useCallback, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ApiError, cancelJob, getJob, health, renderJob } from "../../api/client";
import { usePolling } from "../../api/poll";
import { RUNNING_STATES, TERMINAL_STATES } from "../../api/types";
import type { JobResponse } from "../../api/types";
import { ClipGrid } from "../../components/ClipGrid";
import { DownloadAll } from "../../components/DownloadAll";
import { FetchProgress } from "../../components/FetchProgress";
import { Icon } from "../../components/Icon";
import { PageHeader } from "../../components/PageHeader";
import { PlanEditor } from "../../components/PlanEditor";
import { PromoBlockers } from "../../components/PromoBlockers";
import { PromoEditor } from "../../components/PromoEditor";
import { PromoVideo } from "../../components/PromoVideo";
import { Publishing } from "../../components/Publishing";
import { RenderPanel } from "../../components/RenderPanel";
import { RenderProgress } from "../../components/RenderProgress";
import { RangeNotice } from "../../components/RangeNotice";
import { StageTimeline } from "../../components/StageTimeline";
import { StateBadge } from "../../components/StateBadge";
import { JobThumbnail } from "../../components/ThumbnailField";
import { useToast } from "../../components/Toasts";
import { useI18n } from "../../i18n/I18nProvider";
import { earlierFiles } from "../../lib/clips";
import {
  awaitsReview, deviceKind, failureKind, finishNoteKind, problemText, safeLink, stateName,
  statusKind, videoName,
} from "../../lib/display";
import { thumbnailFailure } from "../../lib/heldThumbnail";
import { failedPiece, promoBlockers, promoDirty, promoFile, versioned } from "../../lib/promo";
import type { PromoDraft } from "../../lib/promo";
import "./JobPage.css";

function Crumb() {
  const { t } = useI18n();
  return (
    <nav className="crumbs" aria-label={t.app.breadcrumbs}>
      <Link to="/" className="crumb-link">
        <Icon name="arrowLeft" size={14} />
        {t.app.navVideos}
      </Link>
    </nav>
  );
}

export default function JobPage() {
  const { t, ago, languageName } = useI18n();
  const tj = t.job;
  const { id } = useParams<{ id: string }>();
  const [job, setJob] = useState<JobResponse | null>(null);
  const [missing, setMissing] = useState(false);
  const [unreachable, setUnreachable] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [unsaved, setUnsaved] = useState(false);
  // A promo's plan as it is being edited, and whether the part of the server that
  // draws promos is up. null = not known.
  const [promoDraft, setPromoDraft] = useState<PromoDraft | null>(null);
  const [motionReady, setMotionReady] = useState<boolean | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const { push } = useToast();

  const reload = useCallback(async () => {
    if (!id) return;
    try {
      setJob(await getJob(id));
      setUnreachable(false);
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 404) setMissing(true);
      else setUnreachable(true);
    }
  }, [id]);

  // 2s while working, 10s parked at planned, stopped once terminal.
  const interval =
    job === null ? 2000 :
    TERMINAL_STATES.has(job.state) ? null :
    job.state === "planned" ? 10_000 : 2000;
  usePolling(reload, missing ? null : interval);

  const refreshMotion = useCallback(async () => {
    try {
      setMotionReady((await health()).motion_ready);
    } catch {
      setMotionReady(null);
    }
  }, []);
  const waitingPromo = job?.options.kind === "promo" && !RUNNING_STATES.has(job.state);
  usePolling(refreshMotion, waitingPromo ? 30_000 : null);

  async function onRender() {
    if (!id) return;
    // The saved list is what gets made, so edits nobody saved are said first.
    if (editsUnsaved) {
      setChoosing(true);
      return;
    }
    try {
      setJob(await renderJob(id)); // 202 -> queued; polling resumes automatically
    } catch (exc) {
      push(problemText(exc, t));
    }
  }

  async function onCancel() {
    if (!id) return;
    try {
      setJob(await cancelJob(id));
    } catch (exc) {
      push(problemText(exc, t));
    }
  }

  if (missing) {
    return (
      <div className="page">
        <div className="empty">
          <p className="empty-title">{tj.notFoundTitle}</p>
          <p className="empty-body">{tj.notFoundBody}</p>
          <Link to="/" className="btn">{t.common.back}</Link>
        </div>
      </div>
    );
  }

  if (!job) {
    return (
      <div className="page" aria-busy="true">
        <Crumb />
        <div className="skeleton-title" />
        <div className="skeleton-row" />
      </div>
    );
  }

  const running = RUNNING_STATES.has(job.state);
  const isPromo = job.options.kind === "promo";
  const promo = isPromo ? job.promo : null;
  // A promo with no pieces is still a plan: they can be added by hand.
  const hasPlan = isPromo ? promo !== null : job.clips.length > 0;
  const canRender = hasPlan && !running;
  const blockers = promo ? promoBlockers(promo, promoDraft, job.options) : [];
  const editsUnsaved = promo
    ? promoDraft !== null && promoDirty(promo, promoDraft)
    : unsaved;
  const make = isPromo ? t.promo.make : tj.make;
  const remake = isPromo ? t.promo.remake : tj.remake;
  const awaitingReview = awaitsReview(job);
  const name = videoName(job);
  const noteKind = finishNoteKind(job);
  const language = languageName(job.language);
  const earlier = earlierFiles(job.state, job.outputs);
  const status = statusKind(job);
  const failure = t.failure[failureKind(job.error)];
  const device = deviceKind(job.device);
  const link = safeLink(job.url);
  const made = isPromo ? promoFile(job.state, job.outputs) : null;
  const badPiece = promo && job.state === "failed" ? failedPiece(job.error) : null;
  const thumbnailFailed = isPromo ? thumbnailFailure(location.state) : null;

  return (
    <div className="page">
      <PageHeader
        eyebrow={<Crumb />}
        title={<span dir="auto">{name}</span>}
        aside={<StateBadge state={job.state} kind={job.options.kind} />}
        actions={
          <>
            {running && (
              <button className="btn" onClick={onCancel}>
                <Icon name="pause" size={16} />
                {tj.stop}
              </button>
            )}
            {canRender && !awaitingReview && (
              <button className="btn btn-primary" ref={opener} aria-expanded={choosing}
                aria-controls={choosing ? "render-panel" : undefined}
                onClick={() => setChoosing((open) => !open)}>
                <Icon name="film" size={16} />
                {job.outputs.length > 0 ? remake : make}
              </button>
            )}
          </>
        }
      />

      {unreachable && (
        <div className="banner banner-error" role="alert">
          <Icon name="alert" />
          <span>{t.common.connectionLost}</span>
        </div>
      )}

      <section className="status-panel" aria-label={t.stage.aria}>
        <StageTimeline state={job.state} source={job.source} kind={job.options.kind} />

        {/* What happened in plain words, then what to do. A failed job with a
            list can be made again; one that failed earlier has to be added
            again, because nothing on the server restarts it. */}
        {status === "failed" ? (
          <div className="banner banner-error" role="alert">
            <Icon name="alert" />
            <div>
              <strong>{failure.what}</strong> {failure.fix}
              <div className="failure-next">
                {!hasPlan ? tj.retryAdd
                  : blockers.length > 0 ? null
                  : (isPromo ? t.promo : tj).retryMake(job.outputs.length > 0 ? remake : make)}
                {promo && badPiece !== null && badPiece <= promo.pieces.length
                  && <> <a href="#plan">{t.promo.failedPiece(badPiece)}</a></>}
              </div>
            </div>
          </div>
        ) : (
          <p className="status-message">
            <strong>{stateName(t, job.state, job.options.kind)}</strong>
            <span className="status-detail">
              {(isPromo ? t.promo.status[status] : undefined) ?? t.status[status]}
            </span>
          </p>
        )}
        {/* The server's own words, one click away: they name the model, the
            file and the step, which is what someone fixing a problem needs
            and nobody else does. */}
        {(job.error || job.message) && (
          <details className="tech">
            <summary>{t.common.technical}</summary>
            {job.error && <p className="mono" dir="auto">{job.error}</p>}
            {job.message && <p className="mono" dir="auto">{job.message}</p>}
          </details>
        )}

        {/* Directly under the message it quantifies. Only while state=fetching:
            afterwards the record still holds the closing reading, but a finished
            download reported as live progress is the timeline lying, and the
            state machine has already moved on. */}
        {job.state === "fetching" && <FetchProgress progress={job.fetch_progress} />}
        {/* Same rule: only while the clips are being made. The record keeps
            the closing reading afterwards, and a finished render reported as
            live progress is the timeline lying. */}
        {job.state === "rendering" && <RenderProgress progress={job.render_progress} promo={isPromo} />}
      </section>

      {/* While the plan waits for review the card below says this, beside its button. */}
      {promo && canRender && !awaitingReview && !choosing && (
        <PromoBlockers id="promo-blockers" blockers={blockers} plan={promoDraft ?? promo} />
      )}

      {thumbnailFailed && (
        <div className="banner banner-warn" role="alert">
          <Icon name="alert" />
          <span>{t.promo.thumbFailedOnAdd} <a href="#thumbnail">{t.promo.thumbGoTo}</a></span>
        </div>
      )}

      {made && (
        <Publishing job={job}>
          <PromoVideo output={made} title={job.options.episode_title || job.source_title || name} />
        </Publishing>
      )}

      {/* The hand-off. The job is waiting on the reader, so this says so and
          puts the one action that moves it forward right next to the words. */}
      {awaitingReview && (
        <div className="callout">
          <div className="callout-body">
            <p className="callout-title">
              {!promo ? tj.reviewTitle
                : promo.pieces.length > 0 ? t.promo.readyTitle : t.promo.noPieces}
            </p>
            <p className="callout-text">
              {!promo ? tj.reviewBody(job.clips.length)
                : promo.pieces.length > 0 ? t.promo.readyBody(promo.pieces.length)
                : t.promo.readyEmpty}
            </p>
          </div>
          <div className="callout-actions">
            <a className="btn btn-ghost" href="#plan">{promo ? t.promo.check : tj.reviewCheck}</a>
            <button className="btn" ref={opener} aria-expanded={choosing}
              aria-controls={choosing ? "render-panel" : undefined}
              onClick={() => setChoosing((open) => !open)}>
              {promo ? t.promo.changeLook : tj.changeLook}
            </button>
            <button className="btn btn-primary" onClick={onRender}
              disabled={blockers.length > 0}
              aria-describedby={blockers.length > 0 ? "promo-blockers" : undefined}
              title={promo ? undefined : tj.makeTip}>
              <Icon name="film" size={16} />
              {make}
            </button>
          </div>
          {/* The open panel says both of these itself, next to its own button. */}
          {promo && !choosing && (blockers.length > 0 || motionReady === false) && (
            <div className="callout-notes">
              <PromoBlockers id="promo-blockers" blockers={blockers} plan={promoDraft ?? promo} />
              {motionReady === false && (
                <div className="banner banner-warn" role="status">
                  <Icon name="info" />
                  <span>{t.promo.makeDown}</span>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {choosing && canRender && (
        <RenderPanel
          job={job}
          unsaved={editsUnsaved}
          promoDraft={promoDraft}
          onStarted={(started) => {
            setChoosing(false);
            setJob(started); // 202 -> queued; polling resumes automatically
          }}
          onClose={() => {
            setChoosing(false);
            opener.current?.focus();
          }}
        />
      )}

      {/* Above the clips, because it qualifies every one of them. A viewer who
          has already scrolled into the grid is not coming back up to find out
          that two of what they are looking at are 24 seconds long. */}
      <RangeNotice clips={job.clips} options={job.options} />

      {/* Above the clips for the same reason. The note is the server's own
          words; the sentence before it says what it means, and calls the clips
          Finished only when `finish_used` does. */}
      {job.finish_note && (
        <div role="status" className={
          `banner ${isPromo || noteKind === "finished" ? "banner-info" : "banner-warn"}`}>
          <Icon name="info" />
          <div>
            {isPromo ? t.promo.worthKnowing
              : noteKind === "finished" ? tj.finishWorthKnowing
              : noteKind === "partly" ? tj.finishPartly
              : noteKind === "captions" ? tj.finishFellBack
              : tj.finishNote}
            <div className="server-note" dir="auto">{job.finish_note}</div>
          </div>
        </div>
      )}

      {/* Made videos that cannot be tied to the list below: it was saved again
          after they were made, or the run that made them stopped early. They
          stay watchable and downloadable, on their own and above the list,
          where the clips have always been. */}
      {earlier.length > 0 && (
        <section className="section" aria-labelledby="earlier-title">
          <div className="section-head">
            <h2 className="card-title" id="earlier-title">
              {isPromo ? t.promo.earlierTitle : tj.earlierTitle(earlier.length)}
            </h2>
            {!isPromo && <DownloadAll outputs={earlier} />}
          </div>
          <p className="section-sub earlier-sub">{isPromo ? t.promo.earlierSub : tj.earlierSub}</p>
          <ClipGrid outputs={isPromo ? earlier.map(versioned) : earlier} />
        </section>
      )}

      {/* The key forces exactly ONE remount: the transition from "no plan yet"
          to "a plan arrived", which is when the editor's lazily-seeded draft
          must be re-seeded. Keying on the clip COUNT remounted it on every save
          that added or removed a clip too, which threw away the "these are the
          snapped boundaries" notice at the moment it matters most. */}
      <div id="plan" className="anchor">
        {promo ? (
          <PromoEditor key={job.id} job={job} plan={promo} onSaved={reload} onDraft={setPromoDraft} />
        ) : (
          <Publishing job={job}>
            <PlanEditor
              key={`${job.id}-${job.clips.length === 0 ? "empty" : "seeded"}`}
              jobId={job.id}
              job={job}
              onSaved={reload}
              onUnsaved={setUnsaved}
            />
          </Publishing>
        )}
      </div>

      {isPromo && (
        <JobThumbnail key={job.id} job={job} failed={thumbnailFailed}
          onUploaded={() => {
            if (thumbnailFailed) navigate(".", { replace: true, state: null });
            void reload();
          }} />
      )}

      <div className="detail-grid">
        {job.word_count > 0 && (
          <div className="card">
            <div className="card-head">
              <h2 className="card-title">{tj.textTitle}</h2>
              <p className="card-sub">{tj.textSub(job.word_count, language ?? t.common.notYet)}</p>
            </div>
            <p className="muted">{isPromo ? t.promo.textBody : tj.textBody}</p>
            {/* null means the check never ran, so it says nothing — not zeros. */}
            {job.spelling && (
              <div className="spelling">
                {job.spelling.note && (
                  <p>{tj.spellProblem} <span className="server-note" dir="auto">{job.spelling.note}</span></p>
                )}
                {job.spelling.fixed > 0 && <p>{tj.spellFixed(job.spelling.fixed)}</p>}
                {job.spelling.refused > 0 && <p>{tj.spellRefused(job.spelling.refused)}</p>}
                {!job.spelling.note && job.spelling.fixed === 0 && job.spelling.refused === 0
                  && <p>{tj.spellNothing}</p>}
              </div>
            )}
            <Link className="btn" to={`/jobs/${job.id}/transcript`}>
              <Icon name="edit" size={16} />
              {tj.textCta}
            </Link>
          </div>
        )}

        <div className="card">
          <div className="card-head">
            <h2 className="card-title">{tj.detailsTitle}</h2>
            <p className="card-sub">{tj.detailsSub}</p>
          </div>
          <dl className="dl">
            <dt>{tj.dSource}</dt>
            <dd>
              {t.source[job.source]}
              {job.has_srt && <span dir="ltr"> · SRT</span>}
              {job.source === "youtube" && job.url && (
                <>
                  {" · "}
                  {/* A link only when the address is https: an href is where
                      any other kind would run. */}
                  {link
                    ? <a className="mono" dir="ltr" href={link} target="_blank" rel="noreferrer noopener">{job.url}</a>
                    : <span className="mono" dir="ltr">{job.url}</span>}
                </>
              )}
            </dd>

            {/* Shown once it is known, and as "not yet" while the job is still
                on its way there. A finished job with none never ran that step
                (its text came from YouTube's captions), so it has no row. */}
            {(job.device || running) && (
              <>
                <dt>{tj.dDevice}</dt>
                <dd>{device ? t.device[device] : job.device ?? t.common.notYet}</dd>
              </>
            )}

            {/* Only when a fallback actually happened: "" means no captions were
                burned in at all (not the same as "pop was used", so never shown
                as a style), and a match means the request was honoured — neither
                is news. A fallback the UI hides here is one discovered only in
                the rendered clip. */}
            {job.caption_style_used
              && job.caption_style_used !== job.options.caption_style
              && (
                <>
                  <dt>{tj.dCaptions}</dt>
                  <dd><span className="plan-warn">{tj.dCaptionsFallback}</span></dd>
                </>
              )}

            {/* What was made, never what was asked for: empty until it is made. */}
            {job.options.finish === "template" && (
              <>
                <dt>{tj.dLook}</dt>
                <dd>
                  {job.finish_used === "template" ? `${tj.lookFinished} · ${t.options.templates[job.options.template ?? "saffron"].name}`
                    : job.finish_used === "captions" ? tj.lookCaptions
                    : tj.lookAsked}
                </dd>
              </>
            )}

            <dt>{tj.dLanguage}</dt>
            <dd>{language ?? t.common.notYet}</dd>

            <dt>{tj.dWords}</dt>
            <dd>
              {job.word_count > 0
                ? <>{t.common.words(job.word_count)}{job.transcript_cached ? ` ${tj.dCached}` : ""}</>
                : t.common.notYet}
            </dd>

            <dt>{tj.dCreated}</dt>
            <dd>{ago(job.created_at)}</dd>

            <dt>{tj.dUpdated}</dt>
            <dd>{ago(job.updated_at)}</dd>

            <dt>{tj.dId}</dt>
            <dd><span className="mono" dir="ltr">{job.id}</span></dd>
          </dl>
        </div>
      </div>
    </div>
  );
}
