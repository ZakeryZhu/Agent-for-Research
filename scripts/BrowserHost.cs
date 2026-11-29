using System;
using System.IO;
using System.Diagnostics;
using System.Threading;
using System.Web.Script.Serialization;
using System.Collections.Generic;

// Binary stdin/stdout only: this process is launched by Chrome/Edge, never a
// console window. The extension never receives the local backend pairing token.
class BrowserHost {
    static void CopyFlushed(Stream input, Stream output) {
        byte[] buffer=new byte[16384];int count;
        while((count=input.Read(buffer,0,buffer.Length))>0) {
            output.Write(buffer,0,count);
            // Native messaging keeps stdin open for the whole browser session.
            // Each available frame must reach the child before EOF.
            output.Flush();
        }
    }
    static int Main(string[] args) {
        try {
            string root=AppDomain.CurrentDomain.BaseDirectory;
            var serializer=new JavaScriptSerializer();
            var manifest=serializer.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"browser-native-host.json")));
            var allowed=(System.Collections.ArrayList)manifest["allowed_origins"];
            if(args.Length==0 || !allowed.Contains(args[0])) return 2;
            string python=Path.Combine(root,".runtime","python.exe");
            string script=Path.Combine(root,"backend","src","zotero_research","browser_host_entry.py");
            var info=new ProcessStartInfo(python,"-X utf8 \""+script+"\"");
            info.WorkingDirectory=root;info.UseShellExecute=false;info.CreateNoWindow=true;
            info.RedirectStandardInput=true;info.RedirectStandardOutput=true;info.RedirectStandardError=true;
            using(var process=Process.Start(info)) {
                var input=new Thread(()=>{try {CopyFlushed(Console.OpenStandardInput(),process.StandardInput.BaseStream);process.StandardInput.Close();}catch{}});
                input.IsBackground=true;input.Start();
                var errors=new Thread(()=>{try {process.StandardError.ReadToEnd();}catch{}});
                errors.IsBackground=true;errors.Start();
                CopyFlushed(process.StandardOutput.BaseStream,Console.OpenStandardOutput());
                process.WaitForExit();return process.ExitCode;
            }
        } catch {return 1;}
    }
}
