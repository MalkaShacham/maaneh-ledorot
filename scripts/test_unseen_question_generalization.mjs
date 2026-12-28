import assert from 'node:assert/strict';
import fs from 'node:fs';
import {buildAnswerModel, understandQuestion, synthesizeClaims} from '../src/answer-engine.js';
import {buildAnswerModel as buildValidatedAnswer} from '../src/answer-engine-validated.js';

const corpus=JSON.parse(fs.readFileSync(new URL('../data/public-search-index.json',import.meta.url),'utf8')).entries;
const synthetic=(proposition,{title='',family='synthetic-family'}={})=>({
 id:family,title,has_content_evidence:true,status:'Verified',independent_witness:true,
 evidence_family_id:family,response_propositions:[proposition],
 response_proposition_locators:['synthetic inspected body'],
 proposition_source_locator:'synthetic inspected body',documented_circumstances:proposition,
 source_url:`https://example.org/${family}`
});

// These corpus questions were written after the records were reconciled and
// are not route keys. They exercise direct claim retrieval and comparison.
let answer=buildAnswerModel(corpus,'כיצד התבקשו לברר אם קיימים העתקים של מכתבים תורניים?');
assert.equal(answer.answerable,true,'an unseen archive question must be answered from the inspected proposition');
assert.equal(String(answer.sources[0]?.aid),'4666274');
assert(answer.claims.some(c=>c.text.includes('בארכיון')));

answer=buildAnswerModel(corpus,'מה ההבדל בין רוגז חינוכי לכעס פנימי?');
assert.equal(answer.answerable,true,'an unseen comparative question must retrieve the matching inspected talk');
assert.equal(String(answer.sources[0]?.aid),'5959845');
assert(answer.claims.some(c=>c.text.includes('כעס פנימי')));

// Paraphrases are matched at claim level (income/work, education/children,
// pressure/anxiety), without a question-specific hard-coded branch.
answer=buildAnswerModel([
 synthetic('עבודה לשם הכנסה דורשת איזון עם חינוך הילדים והפחתת חרדה')
],'איך משלבים פרנסה וחינוך ילדים בלי לחץ?');
assert.equal(answer.answerable,true,'semantic paraphrases in the inspected claim must be retrievable');

// Metadata can nominate a candidate but cannot make it answerable.
answer=buildAnswerModel([
 synthetic('המסמך עוסק בחינוך ילדים',{title:'ארכיון העתקים של מכתבים תורניים'})
],'כיצד התבקשו לברר אם קיימים העתקים של מכתבים תורניים?');
assert.equal(answer.answerable,false,'a title-only match must abstain');

answer=buildAnswerModel(corpus,'מה נאמר על מסע למאדים והקמת מושבה?');
assert.equal(answer.answerable,false,'the engine must abstain when no inspected proposition covers the novel subject');
assert.equal(answer.reason,'insufficient_evidence');

answer=buildValidatedAnswer(corpus,'בספר היום יום, מה הקשר בין אהבת ישראל ליראת שמים ולחסידות?',{mode:'researcher'});
assert.equal(answer.answerable,true);
assert.deepEqual(answer.sources.map(e=>String(e.aid)),['528808']);
assert(answer.claims.every(c=>c.witnesses?.some(w=>w.proposition_source_locator||w.locator)));
assert.equal(answer.research.depth,'deep');

answer=buildValidatedAnswer(corpus,'בספר היום יום מה הקשר בין יראת שמים למושבה על מאדים?');
assert.equal(answer.answerable,false,'missing facets cannot be supplied from an unrelated source');

answer=buildValidatedAnswer(corpus,'מה היום יום מתעד על שליחותו של חסיד ועל הקשר בין השליח למשלח בפעולות היום־יום?',{mode:'researcher'});
assert(answer.answerable,'a relationship in a later clause must not replace the whole compound request');
assert(answer.sources.some(e=>String(e.aid)==='528717'));
assert(answer.research.claim_source_map.some(c=>c.source_locators.some(l=>String(l?.locator??l).includes('172–173'))));
const regularMission=buildValidatedAnswer(corpus,'מה היום יום מתעד על שליחותו של חסיד ועל הקשר בין השליח למשלח בפעולות היום־יום?');
assert(regularMission.answerable,'the regular claim budget must also support inflected Hebrew subjects');
assert(regularMission.sources.some(e=>String(e.aid)==='528717'));

const explicitObjectTopics = understandQuestion('מה ידוע על אהבת ישראל וקביעות בלימוד תורה?').topics;
assert(!explicitObjectTopics.includes('אהבת התורה') && !explicitObjectTopics.includes('אהבת ה׳'));
assert(understandQuestion('מה ההבדל בין אהבת התורה לבין אהבת ה׳?').topics.includes('אהבת ה׳'));

answer=buildValidatedAnswer(corpus,'כיצד משלבים חשבון נפש בחודש אלול עם עבודה בכוח עצמו?',{mode:'researcher'});
for(const aid of ['3316856','3316863']){
 const position=answer.sources.findIndex(e=>String(e.aid)===aid)+1;
 assert(position>0 && answer.claims.some(c=>c.source_numbers.includes(position)&&c.source_locators.length));
}
assert(answer.answerable && answer.research.depth==='deep');

answer=buildValidatedAnswer(corpus,'מה הורה המכתב על גיוס מעות חיטים ועל הקמת מושבה על מאדים?',{mode:'researcher'});
assert.equal(answer.answerable,false);
assert.equal(answer.reason,'compound_subject_evidence_missing');
assert.deepEqual(answer.research.claim_source_map,[]);
assert(answer.insufficient_evidence.some(x=>x.includes('מושבה')));

answer=buildValidatedAnswer(corpus,'מה כתב הרבי על השפעה על יהודי אחד ועל חינוך ילדים יהודים במעשה ולא בדיבור?');
assert(answer.answerable,'evidence about אדם יחיד covers a question phrased as יהודי אחד');
assert(answer.claims.some(c=>c.text.includes('אדם יחיד')&&c.source_locators.length));

console.log('Unseen question generalization, compound scope and joined facets checks passed');

// The claim budget must favor the body that covers the question more fully,
// even when a less specific witness is listed first.
const detailTerms=['זיכרונות','רוסטוב','זמן','מקום','סביבה'];
const detailClaims=['הסופר תיעד זיכרונות מרוסטוב.','הסופר תיעד זיכרונות מרוסטוב וציין זמן מקום וסביבה.'];
const detailSources=detailClaims.map((claim,i)=>({...synthetic(claim,{family:'detail-'+i}),_supporting_propositions:[claim],response_proposition_locators:['body '+i]}));
const detailRank=synthesizeClaims(detailSources,{topics:[],intent:'explanation',terms:detailTerms},1);
assert.equal(detailRank[0].text,detailClaims[1]);
assert.equal(detailRank[0].source_locators[0].locator,'body 1');
