import unittest

from analysis.csharp import extract

PROGRAM = b"""global using System.Net.Http;
using DemoApp.Services;

var builder = WebApplication.CreateBuilder(args);
builder.Services
    .AddScoped<IUserInfo, UserInfoService>()
    .AddSingleton<ReportCache>();
var app = builder.Build();
app.MapGet("/ua", (IUserInfo info, string ua) => info.Describe(ua));
app.Run();
"""

USER_INFO = b"""using UAParser;

namespace DemoApp.Services;

public interface IUserInfo
{
    string Describe(string userAgent);
}

[Obsolete("demo")]
public partial class UserInfoService : IUserInfo
{
    private readonly ILogger<UserInfoService> _log;
    private static readonly HttpClient Shared = new();
    public string Name { get => Format(nameof(UserInfoService)); }

    public UserInfoService(ILogger<UserInfoService> log) { _log = log; }

    public string Describe(string userAgent)
    {
        var parser = Parser.GetDefault();
        ClientInfo info = parser.Parse(userAgent);
        _log?.LogInformation("parsed {Ua}", userAgent);
        return Format(info.UA.Family);
    }

    private string Format(string s) => s.Trim();
    private string Format(string s, int width) => s.PadLeft(width);
}
"""

USER_INFO_EXTRA = b"""namespace DemoApp.Services
{
    public partial class UserInfoService : IDisposable
    {
        public void Dispose() { }
    }

    public class ReportCache(UserInfoService users)
    {
        public string Fetch(string url, params string[] tags)
        {
            var client = new HttpClient();
            var body = client.GetStringAsync(url).Result;
            string Local(int n) => body.Substring(n);
            return Local(users.Describe("x").Length);
        }
    }
}
"""

FILES = {
    "Program.cs": PROGRAM,
    "Services/UserInfoService.cs": USER_INFO,
    "Services/UserInfoService.Extra.cs": USER_INFO_EXTRA,
    "Broken.cs": b"public class Broken { void M( { Foo(); }",
    "README.md": b"# not code",
}

NS = "DemoApp.Services"


class ExtractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = extract(FILES)
        cls.symbols = {s.id: s for s in cls.result.symbols}

    def calls(self, caller_id: str, name: str):
        return [c for c in self.result.call_sites if c.caller_id == caller_id and c.name == name]

    def call(self, caller_id: str, name: str):
        found = self.calls(caller_id, name)
        self.assertEqual(len(found), 1, f"expected one call to {name} in {caller_id}, got {found}")
        return found[0]

    # ---- symbols -------------------------------------------------------------------------

    def test_symbol_ids(self):
        expected = {
            f"{NS}.IUserInfo",
            f"{NS}.IUserInfo.Describe(string)",
            f"{NS}.UserInfoService",
            f"{NS}.UserInfoService..ctor(ILogger<UserInfoService>)",
            f"{NS}.UserInfoService.Describe(string)",
            f"{NS}.UserInfoService.Format(string)",
            f"{NS}.UserInfoService.Format(string,int)",
            f"{NS}.UserInfoService.Dispose()",
            f"{NS}.ReportCache",
            f"{NS}.ReportCache.Fetch(string,string[])",
            f"{NS}.ReportCache.Fetch(string,string[]).Local(int)",
            "Program.<Main>$",
        }
        self.assertLessEqual(expected, set(self.symbols))

    def test_partial_class_is_one_symbol_with_all_bases(self):
        parts = [s for s in self.result.symbols if s.id == f"{NS}.UserInfoService"]
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0].bases, ["IUserInfo", "IDisposable"])

    def test_class_fields_include_properties(self):
        self.assertEqual(self.symbols[f"{NS}.UserInfoService"].fields, {
            "_log": "ILogger<UserInfoService>", "Shared": "HttpClient", "Name": "string",
        })

    def test_primary_constructor_parameters(self):
        self.assertEqual(self.symbols[f"{NS}.ReportCache"].parameters, {"users": "UserInfoService"})

    def test_method_facts(self):
        describe = self.symbols[f"{NS}.UserInfoService.Describe(string)"]
        self.assertEqual(describe.kind, "method")
        self.assertEqual(describe.signature, "public string Describe(string userAgent)")
        self.assertEqual(describe.return_type, "string")
        self.assertEqual(describe.parameters, {"userAgent": "string"})
        self.assertEqual(describe.container_id, f"{NS}.UserInfoService")
        # `var parser = Parser.GetDefault()` has no written type: "=" hands the expression to the resolver.
        self.assertEqual(describe.locals, {"parser": "=Parser.GetDefault()", "info": "ClientInfo"})
        self.assertEqual((describe.location.start_line, describe.location.end_line), (19, 25))

    def test_params_parameter_and_var_new_local(self):
        fetch = self.symbols[f"{NS}.ReportCache.Fetch(string,string[])"]
        self.assertEqual(fetch.parameters, {"url": "string", "tags": "string[]"})
        self.assertEqual(fetch.locals, {"client": "HttpClient", "body": "=client.GetStringAsync(url).Result"})

    def test_attributes_stay_out_of_the_signature(self):
        self.assertEqual(self.symbols[f"{NS}.UserInfoService"].signature,
                         "public partial class UserInfoService : IUserInfo")

    def test_local_function(self):
        local = self.symbols[f"{NS}.ReportCache.Fetch(string,string[]).Local(int)"]
        self.assertEqual(local.kind, "function")
        self.assertEqual(local.container_id, f"{NS}.ReportCache")
        self.assertEqual(local.return_type, "string")

    def test_top_level_statements(self):
        main = self.symbols["Program.<Main>$"]
        self.assertEqual(main.kind, "function")
        self.assertEqual((main.location.file, main.location.start_line, main.location.end_line),
                         ("Program.cs", 4, 10))

    def test_library_origin(self):
        result = extract({"Parser.cs": b"namespace UAParser { public class Parser { } }"},
                         origin="library", package="UAParser@3.1.47")
        self.assertEqual([(s.id, s.origin, s.package) for s in result.symbols],
                         [("UAParser.Parser", "library", "UAParser@3.1.47")])

    # ---- call sites ----------------------------------------------------------------------

    def test_expensive_object_in_scoped_service(self):  # demo bug 1
        call = self.call(f"{NS}.UserInfoService.Describe(string)", "GetDefault")
        self.assertEqual((call.receiver, call.callee_text, call.args), ("Parser", "Parser.GetDefault", []))
        self.assertEqual(call.id, "Services/UserInfoService.cs:21:29")
        self.assertEqual(call.location.start_line, 21)

    def test_receivers(self):
        describe = f"{NS}.UserInfoService.Describe(string)"
        self.assertEqual(self.call(describe, "Parse").receiver, "parser")
        log = self.call(describe, "LogInformation")
        self.assertEqual((log.receiver, log.args), ("_log", ['"parsed {Ua}"', "userAgent"]))
        fmt = self.call(describe, "Format")
        self.assertEqual((fmt.receiver, fmt.args), (None, ["info.UA.Family"]))

    def test_new_http_client_and_result(self):  # demo bugs 3 and 4
        fetch = f"{NS}.ReportCache.Fetch(string,string[])"
        new = self.call(fetch, "HttpClient")
        self.assertEqual((new.kind, new.callee_text, new.args), ("new", "new HttpClient", []))
        self.assertEqual(self.call(fetch, "GetStringAsync").receiver, "client")
        self.assertEqual(self.call(fetch, "Describe").receiver, "users")
        self.assertEqual(self.call(fetch, "Local").receiver, None)
        self.assertEqual(len(self.calls(f"{fetch}.Local(int)", "Substring")), 1)

    def test_di_registrations_in_a_fluent_chain(self):
        add_scoped = self.call("Program.<Main>$", "AddScoped")
        self.assertEqual(add_scoped.type_args, ["IUserInfo", "UserInfoService"])
        self.assertEqual(add_scoped.receiver, "builder.Services")
        self.assertEqual(add_scoped.location.start_line, 6)
        add_singleton = self.call("Program.<Main>$", "AddSingleton")
        self.assertEqual(add_singleton.type_args, ["ReportCache"])
        self.assertEqual(add_singleton.receiver, "builder.Services.AddScoped<IUserInfo, UserInfoService>()")
        self.assertEqual(add_singleton.location.start_line, 7)

    def test_map_handler_lambda_is_its_own_symbol(self):
        handler = self.symbols["Program.<Main>$.MapGet@9"]
        self.assertEqual((handler.kind, handler.name, handler.parent_id), ("lambda", 'MapGet "/ua"', "Program.<Main>$"))
        self.assertEqual(handler.parameters, {"info": "IUserInfo", "ua": "string"})
        self.assertEqual(self.call(handler.id, "Describe").receiver, "info")  # runs per request, not at startup
        self.assertEqual(len(self.calls("Program.<Main>$", "MapGet")), 1)

    def test_other_lambdas_belong_to_the_enclosing_symbol(self):
        result = extract({"C.cs": b"class C { void M() { Task.Run(() => Work()); } void Work() { } }"})
        work = [c for c in result.call_sites if c.name == "Work"]
        self.assertEqual([c.caller_id for c in work], ["C.M()"])

    def test_method_references(self):
        source = b"""class C {
    void M(int value) {
        Task.Run(Refresh);
        button.Click += OnClick;
        Func<int> f = Compute;
        handler = this.OnTick;
        Use(value, nameof(Refresh));
    }
}"""
        refs = [(c.name, c.receiver, c.args) for c in extract({"C.cs": source}).call_sites if c.kind == "ref"]
        self.assertEqual(refs, [
            ("Refresh", None, None), ("OnClick", None, None), ("Compute", None, None), ("OnTick", "this", None),
        ])
        self.assertEqual(self.symbols[f"{NS}.ReportCache.Fetch(string,string[]).Local(int)"].parent_id,
                         f"{NS}.ReportCache.Fetch(string,string[])")

    def test_initializer_and_accessor_calls_belong_to_the_class(self):
        cls = f"{NS}.UserInfoService"
        shared = self.call(cls, "HttpClient")
        self.assertEqual((shared.kind, shared.callee_text), ("new", "new()"))
        self.assertEqual(len(self.calls(cls, "Format")), 1)

    def test_nameof_is_not_a_call(self):
        self.assertEqual([c for c in self.result.call_sites if c.name == "nameof"], [])

    def test_ids_are_unique_and_callers_exist(self):
        ids = [c.id for c in self.result.call_sites]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual({c.caller_id for c in self.result.call_sites}, set(self.symbols))
        self.assertEqual(len(self.result.symbols), len(self.symbols))

    def test_if_directive_inside_a_method_chain(self):
        source = b"""namespace Lib {
public class Loader {
#if NET8_0
    public void Modern() { }
#endif
    static Stream Open() {
        return typeof(Loader)
#if REFLECTION_EXTENSIONS
            .GetTypeInfo()
#endif
            .Assembly.GetManifestResourceStream("rules.yaml");
    }
}
}"""
        result = extract({"Loader.cs": source})
        self.assertEqual(result.files_with_errors, [])
        self.assertIn("Lib.Loader.Modern()", {s.id for s in result.symbols})
        calls = {c.name: c for c in result.call_sites}
        self.assertEqual(calls["GetManifestResourceStream"].receiver, "typeof(Loader).GetTypeInfo().Assembly")
        self.assertEqual(calls["GetManifestResourceStream"].location.start_line, 11)  # lines don't move

    # ---- files ---------------------------------------------------------------------------

    def test_files(self):
        self.assertEqual(self.result.files_with_errors, ["Broken.cs"])
        self.assertNotIn("README.md", self.result.usings)
        self.assertEqual(self.result.usings["Program.cs"], ["System.Net.Http", "DemoApp.Services"])
        self.assertEqual(self.result.usings["Services/UserInfoService.cs"], ["UAParser"])


if __name__ == "__main__":
    unittest.main()
