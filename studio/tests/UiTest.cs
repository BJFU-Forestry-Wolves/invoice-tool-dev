#if TEST
using System;
using System.IO;
using System.Linq;
using System.Drawing;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;
sealed partial class Desk {
    static string TestRoot=Environment.GetEnvironmentVariable("PIAOJIAN_TEST_ROOT");
    void Log(string text){File.AppendAllText(Path.Combine(TestRoot,"test.log"),text+"\r\n");}
    async Task<string> JS(string script){return await view.CoreWebView2.ExecuteScriptAsync(script);}
    async Task WaitFor(string expr){for(int i=0;i<130;i++){if(await JS("Boolean("+expr+")")=="true")return;await Task.Delay(150);}throw new Exception("Timed out: "+expr+"\n"+await JS("document.body.innerText.slice(-450)"));}
    async Task Hit(string selector){await WaitFor("document.querySelector('"+selector+"') && !document.querySelector('"+selector+"').disabled");await JS("document.querySelector('"+selector+"').click()");await Task.Delay(100);}
    async Task Snap(string name){await Task.Delay(170);using(var f=File.Create(Path.Combine(TestRoot,name+".png")))await view.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,f);}
    async Task DropFile(){
        var web=view.CoreWebView2;
        await JS("const fi=document.createElement('input');fi.type='file';fi.id='dragTest';fi.hidden=true;document.body.append(fi)");
        var doc=await web.CallDevToolsProtocolMethodAsync("DOM.getDocument","{}");
        var docRoot=(System.Collections.Generic.Dictionary<string,object>)((System.Collections.Generic.Dictionary<string,object>)json.DeserializeObject(doc))["root"];
        var query=await web.CallDevToolsProtocolMethodAsync("DOM.querySelector",json.Serialize(new{nodeId=docRoot["nodeId"],selector="#dragTest"}));
        object nid=((System.Collections.Generic.Dictionary<string,object>)json.DeserializeObject(query))["nodeId"];
        var paths=Directory.GetFiles(Path.Combine(TestRoot,"inputs"));
        await web.CallDevToolsProtocolMethodAsync("DOM.setFileInputFiles",json.Serialize(new{nodeId=nid,files=new[]{paths[0]}}));
        await JS("(()=>{const dt=new DataTransfer();dt.items.add(document.querySelector('#dragTest').files[0]);const target=document.getElementById('drop');for(const k of ['dragenter','dragover','drop'])target.dispatchEvent(new DragEvent(k,{dataTransfer:dt,bubbles:true,cancelable:true}));})()");
        await WaitFor("state.rows.length===1 && !state.busy");Log("PASS: real file object dropped on the import area");
    }
    async void TestReady(object sender,CoreWebView2NavigationCompletedEventArgs evt){
        try{
            Log("Navigation "+evt.IsSuccess+" "+evt.WebErrorStatus);
            await WaitFor("typeof state!=='undefined' && state.loaded");
            if(File.Exists(Path.Combine(TestRoot,"first-pass"))){
                await WaitFor("state.rows.length===2 && state.rows.some(r=>r.fields.uploader==='测试')");
                Log("Persistence verified");ClientSize=new Size(908,626);await Snap("small");
                await JS("document.querySelector('#search').value='示例 1.pdf';document.querySelector('#search').dispatchEvent(new Event('input'))");
                await WaitFor("state.filtered.length===1");await Hit("#checkAll");await Hit("[data-action=export]");await WaitFor("document.getElementById('dest')?.value===info.downloadDir");await Snap("export");
                // Change permissions/availability between opening the dialog and confirming it.
                // Use only the test sandbox, never the real Windows Downloads folder.
                Directory.Delete(downloads, false);
                File.WriteAllText(downloads,"DEMO");
                await Hit("[data-action=write]");
                await WaitFor("!state.busy && document.querySelector('.formerror').innerText.includes('更改')");await Snap("retry");
                if(Directory.Exists(Path.Combine(TestRoot,"票笺导出")))throw new Exception("Unexpected fallback on failed write");
                await Hit("[data-action=cancel]");await Hit("[data-action=export]");
                await WaitFor("document.querySelector('#dest')?.value.endsWith('票笺导出') && document.querySelector('#destNotice').innerText.includes('不可写')");
                await Snap("fallback");
                if(Directory.Exists(Path.Combine(TestRoot,"票笺导出")))throw new Exception("Premature fallback export");
                await Hit("[data-action=write]");await WaitFor("document.querySelector('.exportdone')");await Snap("complete");await Hit("[data-action=cancel]");
                if(Directory.GetFiles(Path.Combine(TestRoot,"票笺导出"),"*.xlsx",SearchOption.AllDirectories).Length!=1)throw new Exception("Missing fallback workbook");
                File.Delete(downloads);Directory.CreateDirectory(downloads);
                Log("PASS: unavailable folder, prompt, confirmed fallback export, no silent redirect");
                await Hit("#checkAll");await Hit("[data-action=export]");await WaitFor("document.querySelector('#dest')?.value===info.downloadDir");
                await Hit("[data-action=location]");await WaitFor("document.getElementById('dest').value.endsWith('exports')");await Hit("[data-action=write]");await WaitFor("document.querySelector('.exportdone')");await Hit("[data-action=cancel]");
                if(Directory.GetFiles(Path.Combine(TestRoot,"exports"),"*.pdf",SearchOption.AllDirectories).Length!=1)throw new Exception("Expected one selected PDF");
                await Hit("nav [data-view=history]");await WaitFor("document.querySelector('.historyrow')");await Hit("nav [data-view=all]");await Hit("#checkAll");await Hit("[data-action=archive]");await WaitFor("state.rows.every(r=>r.archived)");await Hit("[data-action=goArchive]");await Hit("#checkAll");await Hit("[data-action=restore]");await WaitFor("state.rows.every(r=>!r.archived)");await Hit("[data-action=home]");await Hit("[data-action=settings]");await Hit("[data-action=savePrefs]");await Hit("[data-action=help]");await Hit("[data-action=cancel]");await Hit("[data-action=filters]");await Hit("[data-action=apply]");
                Log("PASS: search, selective export, folder override, history, archive and restore, settings, help, filters");
            }else{
                await Snap("empty");await DropFile();await Hit("[data-action=pick]");await WaitFor("state.rows.length===2&&!state.busy");await Snap("pending");await Hit("[data-action=none]");await Hit("[data-action=read]");
                await WaitFor("state.rows.length===2 && !state.busy && state.rows.every(r=>r.state==='ready')");Log(await JS("document.querySelector('#stats').innerText"));await Snap("library");
                await Hit("tr.item td:nth-child(2)");await WaitFor("document.getElementById('sheet')?.naturalWidth>0");await Snap("detail");await Hit("[data-action=zoomIn]");await Hit("[data-action=zoomReset]");await JS("document.querySelector('[data-field=uploader]').value='测试'");await Hit("[data-action=save]");await WaitFor("!modal.open");
                await Hit("[data-action=folder]");await WaitFor("document.getElementById('banner').innerText.includes('未重复添加')");
                if(Directory.Exists(Path.Combine(TestRoot,"exports")))throw new Exception("Premature export");
                File.WriteAllText(Path.Combine(TestRoot,"first-pass"),"ok");Log("PASS: import, recognize, preview, edit, folder deduplication, no automatic exports");
            }
        }catch(Exception e){Log(e.ToString());Environment.ExitCode=1;}
        finally{busy=false;Close();}
    }
}
#endif
