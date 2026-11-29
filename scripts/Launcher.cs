using System;
using System.IO;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;
class Launcher {
  static string Hash(string path) { using(var stream=File.OpenRead(path)) using(var h=SHA256.Create()) return BitConverter.ToString(h.ComputeHash(stream)).Replace("-", "").ToLowerInvariant(); }
  [STAThread] static void Main() {
    try {
      string folder=AppDomain.CurrentDomain.BaseDirectory;
      string python=Path.Combine(folder,".runtime","pythonw.exe");
      string manifest=Path.Combine(folder,"runtime-manifest.json");
      var serializer=new JavaScriptSerializer();
      var values=serializer.Deserialize<System.Collections.Generic.Dictionary<string,string>>(File.ReadAllText(manifest));
      foreach(var entry in values) {
        var path=Path.GetFullPath(Path.Combine(folder,entry.Key));
        if(!path.StartsWith(Path.GetFullPath(folder),StringComparison.OrdinalIgnoreCase)||Hash(path)!=entry.Value) throw new Exception("运行文件校验失败，请重新解压完整组件。");
      }
      string home=Environment.GetEnvironmentVariable("ZRA_HOME");
      if(String.IsNullOrEmpty(home))home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"ZoteroResearchAgent");
      Directory.CreateDirectory(home);
      string launcher=Path.Combine(folder,"启动科研助手.exe");
      File.WriteAllText(Path.Combine(home,"installation.json"),serializer.Serialize(new {service="zotero-research-agent",protocol=1,launcher=launcher,sha256=Hash(launcher)}),new UTF8Encoding(false));
      var start=new ProcessStartInfo(python,"-m zotero_research.launcher") {WorkingDirectory=folder,UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden};
      start.EnvironmentVariables["ZRA_HOME"]=home;
      Process.Start(start);
      if(Path.GetFileName(Application.ExecutablePath).StartsWith("安装"))MessageBox.Show("本地运行组件已启动。\n在 Zotero 安装插件后，打开设置 → 科研助手 → 授权启动／重连。\n以后无需手动打开终端。", "科研助手");
    }catch(Exception e){MessageBox.Show(e.Message,"科研助手启动失败",MessageBoxButtons.OK,MessageBoxIcon.Error);}
  }
}
