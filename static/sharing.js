import {$,$$,h,guard,toast} from "./ui.js";

// Mounting only reads local status. Publishing always requires a deliberate
// selection, rights/public-visibility confirmations and a separate button click.
export async function mountSharing(container,ctx,b){
  const endpoint="/api/sharing/boards/"+encodeURIComponent(b.id);
  const state=await ctx.api(endpoint);
  const frames=b.frames.filter(f=>f.shot_id&&f.type!=="note");
  container.innerHTML=`<section class="public-sharing"><h3>Public view-only snapshot</h3><p>${h(state.message)}</p>${state.configured?`<p>This writes only your chosen images, titles and attribution to the operator’s public host. Everyone with the link can view or copy it.</p><form data-publish-share><label>Public title<input name="public-title" value="${h(b.title)}" maxlength="200" required></label><fieldset><legend>Choose up to 50 image frames</legend>${frames.length?frames.map((f,i)=>`<label><input type="checkbox" name="share-frame" value="${h(f.id)}"> ${String(i+1).padStart(2,"0")} / ${h(f.title||"Untitled frame")}</label>`).join(""):"<p>Pin an image to this canvas first.</p>"}</fieldset><label><input type="checkbox" name="include-notes"> Include selected frames’ notes</label><label><input type="checkbox" name="include-board-notes"> Include this board’s project notes</label><label><input type="checkbox" name="rights" required> I have permission to publish each selected image and its notes with the displayed attribution.</label><label><input type="checkbox" name="public" required> I understand this selection will be publicly accessible to anyone with the link.</label><button type="submit" class="primary" ${frames.length?"":"disabled"}>Publish selected snapshot</button></form>`:"<p>Public sharing is optional. An operator can enable a separate static host; see the sharing guide. Your live workspace stays private.</p>"}<div data-share-links></div></section>`;
  const list=$("[data-share-links]",container);
  const publicLink=value=>{try{const url=new URL(value);return url.protocol==="https:"&&!url.username&&!url.password?url.href:null;}catch{return null;}};
  function renderLinks(shares){
    list.innerHTML=shares.length?`<h4>Snapshot links</h4>${shares.map(s=>`<div class="share-entry"><p>${s.revoked_at?"Revoked":`${Number(s.frame_count)||0} image${s.frame_count===1?"":"s"} · ${s.notes_included?"with frame notes":"without frame notes"}`}</p>${s.revoked_at?"":`<p>${publicLink(s.url)?`<a href="${h(publicLink(s.url))}" target="_blank" rel="noopener noreferrer">${h(s.url)}</a>`:h(s.url)}</p><button type="button" data-revoke="${h(s.token)}">Revoke this link</button>`}</div>`).join("")}`:"";
    $$("[data-revoke]",list).forEach(button=>button.onclick=guard(async()=>{
      if(!window.confirm("Remove this public snapshot from the configured host? Copies or caches held by others cannot be recalled."))return;
      button.disabled=true;
      try{const result=await ctx.api("/api/sharing/revoke/"+encodeURIComponent(button.dataset.revoke),{confirmed:true});toast(result.message);renderLinks((await ctx.api(endpoint)).shares);}finally{button.disabled=false;}
    }));
  }
  renderLinks(state.shares);
  const form=$("[data-publish-share]",container);
  if(form)form.onsubmit=guard(async event=>{
    event.preventDefault();
    const selected=$$("[name=share-frame]:checked",form).map(input=>input.value);
    if(!selected.length||selected.length>50)throw Error("Choose between one and 50 image frames.");
    if(!form.reportValidity())return;
    const button=$("button[type=submit]",form);button.disabled=true;
    try{
      await ctx.api(endpoint,{frame_ids:selected,title:$("[name=public-title]",form).value,include_notes:$("[name=include-notes]",form).checked,include_board_notes:$("[name=include-board-notes]",form).checked,rights_confirmed:$("[name=rights]",form).checked,confirmed:$("[name=public]",form).checked,expected_revision:b.revision});
      toast("The selected snapshot was written to the configured sharing folder.");
      $("[name=rights]",form).checked=false;$("[name=public]",form).checked=false;
      renderLinks((await ctx.api(endpoint)).shares);
    }finally{button.disabled=false;}
  });
}
