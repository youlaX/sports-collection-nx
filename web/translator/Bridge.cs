using System.Text.RegularExpressions;
using System.Runtime.InteropServices.JavaScript;
using System.Runtime.Versioning;


namespace TranslatorWeb
{
/// <summary>Files in and out of the translator's in-memory disk, for the page.</summary>
[SupportedOSPlatform("browser")]
public static partial class Bridge
{
    private const string Out = "/ws/private/self-build/translation", Project = "/ws/build/project.yml";

    /// <summary>
    /// The whole translation in one call. The page puts the files in and takes them out through Emscripten's disk, because
    /// .NET cannot hand anything to JavaScript once its memory is over 2 GB, and Wii Sports Resort needs more.
    /// </summary>
    [JSExport]
    internal static int Build()
    {
        try
        {
            var metadata = $"{Out}/base_translation_output.json";
            Run("translate-recursive", "0x80006310", "--project", Project, "--threads", "1", "--prune-stale", "--output-metadata", metadata);
            Run("generate-data-init", "--project", Project);
            Console.WriteLine($"[web] {SingleFma($"{Out}/functions")} multiply-adds of single values");
            Console.WriteLine($"[web] {Natives($"{Out}/functions")} functions hooked");
            Run("emit-build-shards", "--project", Project, "--base-metadata", metadata, "--base-functions-dir", $"{Out}/functions",
                "--native-source-dir", "/ws/build/wiicompiled-fpscr/runtime/src", "--out", $"{Out}/build_shards");
            return 0;
        }
        catch (Exception e)
        {
            Console.WriteLine($"[web] stopped: {(e as System.Reflection.TargetInvocationException)?.InnerException ?? e}");
            return 1;
        }
    }

    private static void Run(params string[] args)
    {
        var code = typeof(Bridge).Assembly.EntryPoint!.Invoke(null, [args]);
        if (code is int and not 0) throw new InvalidOperationException($"{args[0]} ended with {code}");
        GC.Collect();
    }
    private static readonly Regex SingleWrite = new(@"^PpcF(?:add|sub|mul|div|n?madd|n?msub)sS\w+\((f\d+)\.d, ", RegexOptions.CultureInvariant);
    private static readonly Regex PlainWrite = new(@"^(f\d+)\.d = (.+);$", RegexOptions.CultureInvariant);
    private static readonly Regex OtherWrite = new(@"^(?:PpcSetPairedFprInline\(|Ppc\w+\()(f\d+)(?:\.d)?, ", RegexOptions.CultureInvariant);
    private static readonly Regex Fused = new(@"^(PpcFn?m(?:add|sub)s)StateInline\((f\d+)\.d, (f\d+)\.d, (f\d+)\.d, (f\d+)\.d\);$", RegexOptions.CultureInvariant);
    private static readonly Regex Entry = new(@"^PPC_FPR (f\d+) = (ctx->fpr\[|native_f)", RegexOptions.CultureInvariant);
    private static readonly Regex Copy = new(@"^(?:-?(f\d+)\.d|std::fabs\((f\d+)\.d\))$", RegexOptions.CultureInvariant);
    private static readonly Regex Whole = new(@"^(f\d+) = (.+);$", RegexOptions.CultureInvariant);

    /// <summary>The hand-written functions are called first: web_rules() of source/tooling/natives.py, which the kit carries.</summary>
    private static int Natives(string functions)
    {
        const string rules = "/ws/natives.json";
        if (!File.Exists(rules)) return 0;
        using var list = System.Text.Json.JsonDocument.Parse(File.ReadAllBytes(rules));
        var done = 0;
        foreach (var rule in list.RootElement.EnumerateArray())
        {
            var path = $"{functions}/{rule.GetProperty("file").GetString()}";
            var text = File.ReadAllText(path).Replace("\r\n", "\n");
            foreach (var edit in rule.GetProperty("edits").EnumerateArray())
            {
                string old = edit[0].GetString()!, now = edit[1].GetString()!;
                var found = text.Split(old).Length - 1;
                if (found != edit[2].GetInt32()) throw new InvalidOperationException($"{path}: {found} places fit, not {edit[2].GetInt32()}");
                text = text.Replace(old, now);
            }
            if (rule.TryGetProperty("include", out _))
            {
                var lines = text.Split('\n').ToList();
                var first = lines.FindIndex(l => l.StartsWith("extern \"C\" void func_", StringComparison.Ordinal));
                lines.Insert(lines.FindLastIndex(first, l => l.StartsWith("#include", StringComparison.Ordinal)) + 1, "#include \"natives.h\"");
                text = string.Join('\n', lines);
            }
            File.WriteAllText(path, text);
            done++;
        }
        return done;
    }

    /// <summary>A multiply-add of single-precision values becomes one instruction: single_fma() of source/build_nx.py.</summary>
    private static int SingleFma(string functions)
    {
        var done = 0;
        foreach (var path in Directory.GetFiles(functions, "func_*.cpp"))
        {
            var text = File.ReadAllText(path);
            if (!text.Contains("msubsState") && !text.Contains("maddsState")) continue;
            var single = new Dictionary<string, bool>();
            bool Is(string name) => single.TryGetValue(name, out var v) && v;
            var lines = text.Split('\n');
            for (var i = 0; i < lines.Length; i++)
            {
                var code = lines[i].Trim();
                var f = Fused.Match(code);
                if (f.Success && Is(f.Groups[3].Value) && Is(f.Groups[4].Value) && Is(f.Groups[5].Value))
                {
                    lines[i] = lines[i].Replace(f.Groups[1].Value + "StateInline", f.Groups[1].Value + "SinglesInline");
                    done++;
                }
                Match m;
                if ((m = Entry.Match(code)).Success) single[m.Groups[1].Value] = true;
                else if ((m = SingleWrite.Match(code)).Success) single[m.Groups[1].Value] = true;
                else if ((m = PlainWrite.Match(code)).Success)
                {
                    var value = m.Groups[2].Value;
                    var copy = Copy.Match(value);
                    single[m.Groups[1].Value] = copy.Success ? Is(copy.Groups[1].Success ? copy.Groups[1].Value : copy.Groups[2].Value)
                        : value.Contains("ReadFloat32(") || value.Contains("ReadResolvedFloat32(") || value.Contains("ReadRamFloat32(");
                }
                else if (!code.StartsWith("(void)") && (m = OtherWrite.Match(code)).Success) single[m.Groups[1].Value] = false;
                else if ((m = Whole.Match(code)).Success) single[m.Groups[1].Value] = m.Groups[2].Value.StartsWith("ctx->fpr") || Is(m.Groups[2].Value);
            }
            File.WriteAllText(path, string.Join('\n', lines));
        }
        return done;
    }
}
}

/// <summary>StringBuilder.AppendLine with the line ends of the PC build.</summary>
internal static class WindowsLines
{
    internal static System.Text.StringBuilder AppendWindowsLine(this System.Text.StringBuilder to, string? text = null) => to.Append(text).Append("\r\n");
}