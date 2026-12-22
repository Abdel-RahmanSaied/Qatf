import { expect, test } from "vitest";
import { DEFAULT_OPTIONS } from "../api/types";
import { qualityChecks } from "./quality";
import { renderChanges } from "./remake";

const clip = {start:0,end:36,title:"A clear claim",score:.9,hook:"",why:"",
  emphasis:["one two"],title_accent:"claim",out_of_range:null};
const opts = {...DEFAULT_OPTIONS, min_len:30,max_len:60,finish:"template" as const};
const speech = [{start:4,end:5,text:"one"},{start:5,end:6,text:"two"}];

test("check cuts, accent, duration and quote placement without changing the plan",()=>{
  expect(qualityChecks(clip,opts,speech,40,false)).toEqual([]);
  const result = qualityChecks({...clip,start:4.25,title_accent:"missing"},opts,speech,32,false);
  expect(result).toEqual(expect.arrayContaining(["Accent missing from title.",
    "Highlight not found in speech.","End exceeds source duration.",
    "Cut inside a word. Recheck after saving."]));
  expect(clip.start).toBe(0);
});

test("a kit reaches finished renders only and supports explicit removal",()=>{
  const kit = {...opts, brand_color:"#887766",brand_font:"Tajawal" as const,brand_logo:"A".repeat(12288)};
  expect(renderChanges(opts,kit)).toMatchObject({brand_color:"#887766",brand_font:"Tajawal"});
  expect(renderChanges(kit,{...kit,brand_logo:null})).toEqual({brand_logo:null});
  expect(renderChanges(opts,{...kit,finish:"captions"})).toEqual({finish:"captions"});
});
