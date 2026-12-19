import type { FieldKit } from "./kit";

/** Whether the job stops for review: the biggest behavioural choice on the page, so it is never folded. */
export function ReviewField({ kit }: { kit: FieldKit }) {
  const { value, set, o, reset } = kit;
  return (
    <section className="fieldset fieldset-row">
      <div className="field field-flush">
        <label className="switch" htmlFor="opt-autorender">
          <input id="opt-autorender" type="checkbox" className="toggle" checked={value.auto_render}
            aria-describedby="opt-autorender-help"
            onChange={(e) => set("auto_render", e.target.checked)} />
          {o.autoRender}
        </label>
        <div className="field-help" id="opt-autorender-help">{o.autoRenderHelp}</div>
      </div>
      <button type="button" className="btn btn-ghost btn-sm"
        onClick={reset}>
        {o.reset}
      </button>
    </section>
  );
}
