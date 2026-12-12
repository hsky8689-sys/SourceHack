import unittest

from analysis.csharp import extract, resolve
from analysis.graph import build_graph, chain_to_entry, neighborhood, recursive, view
from sourcehack2026.models import Extraction

PROGRAM = b"""using Demo;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddScoped<IUserInfo, UserInfoService>();
builder.Services.AddScoped<IClock>(sp => new SystemClock());
builder.Services.AddSingleton<ReportCache>();
builder.Services.AddSingleton<IConnectionMultiplexer>(redis);
builder.Services.AddHostedService<Worker>();
builder.Services.AddDemo();
var app = builder.Build();
app.UseMiddleware<TimingMiddleware>();
app.MapGet("/ua", (IUserInfo info, string ua) => info.Describe(ua));
app.Run();
"""

DEMO = b"""namespace Demo;

public interface IUserInfo { string Describe(string userAgent); }
public interface IClock { DateTime Now(); }
public class SystemClock : IClock { public DateTime Now() => DateTime.UtcNow; }

public class UserInfoService : IUserInfo
{
    private readonly IClock _clock;
    private readonly INotifier _notifier;
    private readonly IStore _store;
    private readonly RunnerFactory _factory;

    public UserInfoService(IClock clock, INotifier notifier, IStore store, RunnerFactory factory)
    {
        _clock = clock; _notifier = notifier; _store = store; _factory = factory;
    }

    public string Describe(string userAgent)
    {
        var parser = Parser.GetDefault();
        var stamp = _clock.Now();
        _notifier.Send(userAgent);
        _store.Save(userAgent);
        _factory.Create().Run();
        Task.Run(Refresh);
        var helper = new Helper();
        return Format(Helpers.Trim(userAgent), 10) + this.Format(userAgent);
    }

    private void Refresh() { }
    private string Format(string s) => s;
    private string Format(string s, int width) => s.PadLeft(width);
}

public static class Helpers { public static string Trim(string s) => s.Trim(); }
public class Helper { }

public interface INotifier { void Send(string m); }
public class EmailNotifier : INotifier { public void Send(string m) { } }
public class SmsNotifier : INotifier { public void Send(string m) { } }

public interface IStore { void Save(string v); }
public class StoreA : IStore { public void Save(string v) { } }
public class StoreB : IStore { public void Save(string v) { } }
public class StoreC : IStore { public void Save(string v) { } }
public class StoreD : IStore { public void Save(string v) { } }

public class RunnerFactory { public Runner Create() => new Runner(); }
public class Runner { public void Run() { } }

public class ReportCache(IUserInfo users)
{
    public string Fetch() => users.Describe("x");
}

public class Math2
{
    public int Fact(int n) => n <= 1 ? 1 : n * Fact(n - 1);
    public bool IsEven(int n) => n == 0 || IsOdd(n - 1);
    public bool IsOdd(int n) => n != 0 && IsEven(n - 1);
}

[ApiController]
public class UaController : ControllerBase
{
    private readonly IUserInfo _info;
    public UaController(IUserInfo info) { _info = info; }
    public string Get(string ua) => _info.Describe(ua);
    public string Clock([FromServices] IServiceProvider sp) => sp.GetRequiredService<IClock>().Now().ToString();
}

public abstract class BaseController : ControllerBase { }
public class AdminController : BaseController { public void Purge() => new Runner().Run(); }

public class Worker : BackgroundService
{
    protected override Task ExecuteAsync(CancellationToken token) => Task.CompletedTask;
}

public class TimingMiddleware
{
    public Task InvokeAsync(HttpContext context) => Task.CompletedTask;
}

public static class DemoServices
{
    public static IServiceCollection AddDemo(this IServiceCollection services) => services;
}
"""

LIBRARY = b"namespace UAParser { public class Parser { public static Parser GetDefault() => new Parser(); } }"

DESCRIBE = "Demo.UserInfoService.Describe(string)"
HANDLER = "Program.<Main>$.MapGet@12"


class ResolveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ex = extract({"Program.cs": PROGRAM, "Demo.cs": DEMO})
        cls.res = resolve(cls.ex)

    def edges(self, caller: str, callee_text: str, kind: str = "call"):
        sites = [c for c in self.ex.call_sites
                 if c.caller_id == caller and c.callee_text == callee_text and c.kind == kind]
        self.assertEqual(len(sites), 1, f"{callee_text} in {caller}: {sites}")
        return [e for e in self.res.edges if e.call_site_id == sites[0].id]

    def targets(self, caller: str, callee_text: str, kind: str = "call"):
        return [(e.callee_id, e.resolution) for e in self.edges(caller, callee_text, kind)]

    # ---- resolved: the declared types say where the call goes -------------------------------

    def test_own_methods_pick_the_overload_by_argument_count(self):
        self.assertEqual(self.targets(DESCRIBE, "Format"), [("Demo.UserInfoService.Format(string,int)", "resolved")])
        self.assertEqual(self.targets(DESCRIBE, "this.Format"), [("Demo.UserInfoService.Format(string)", "resolved")])

    def test_static_call(self):
        self.assertEqual(self.targets(DESCRIBE, "Helpers.Trim"), [("Demo.Helpers.Trim(string)", "resolved")])

    def test_method_chain_is_typed_from_return_types(self):
        self.assertEqual(self.targets(DESCRIBE, "_factory.Create"), [("Demo.RunnerFactory.Create()", "resolved")])
        self.assertEqual(self.targets(DESCRIBE, "_factory.Create().Run"), [("Demo.Runner.Run()", "resolved")])
        purge = "Demo.AdminController.Purge()"
        self.assertEqual(self.targets(purge, "new Runner().Run"), [("Demo.Runner.Run()", "resolved")])

    def test_new_without_a_constructor_points_at_the_class(self):
        self.assertEqual(self.targets(DESCRIBE, "new Helper", kind="new"), [("Demo.Helper", "resolved")])

    def test_recursive_calls(self):
        self.assertEqual(self.targets("Demo.Math2.Fact(int)", "Fact"), [("Demo.Math2.Fact(int)", "resolved")])
        self.assertEqual(self.targets("Demo.Math2.IsEven(int)", "IsOdd"), [("Demo.Math2.IsOdd(int)", "resolved")])

    # ---- heuristic: a guess with a stated reason --------------------------------------------

    def test_interface_call_follows_the_di_registration(self):
        [edge] = self.edges(DESCRIBE, "_clock.Now")  # registered with a factory: sp => new SystemClock()
        self.assertEqual((edge.callee_id, edge.resolution), ("Demo.SystemClock.Now()", "heuristic"))
        self.assertEqual(edge.reason, "`_clock` is IClock; DI registers SystemClock")
        for caller in ("Demo.ReportCache.Fetch()", "Demo.UaController.Get(string)"):
            self.assertEqual(self.targets(caller, "users.Describe" if "Report" in caller else "_info.Describe"),
                             [(DESCRIBE, "heuristic")])

    def test_handler_lambda_parameter_is_typed(self):
        self.assertEqual(self.targets(HANDLER, "info.Describe"), [(DESCRIBE, "heuristic")])

    def test_two_implementations_without_di_give_two_edges(self):
        self.assertEqual(set(self.targets(DESCRIBE, "_notifier.Send")), {
            ("Demo.EmailNotifier.Send(string)", "heuristic"), ("Demo.SmsNotifier.Send(string)", "heuristic"),
        })

    def test_method_passed_as_a_delegate(self):
        [edge] = self.edges(DESCRIBE, "Refresh", kind="ref")
        self.assertEqual((edge.callee_id, edge.resolution, edge.reason),
                         ("Demo.UserInfoService.Refresh()", "heuristic", "Refresh passed as a delegate"))

    def test_service_located_from_the_container(self):
        clock = "Demo.UaController.Clock(IServiceProvider)"
        self.assertEqual(self.targets(clock, "sp.GetRequiredService<IClock>"), [("Demo.SystemClock", "heuristic")])
        self.assertEqual(self.targets(clock, "sp.GetRequiredService<IClock>().Now"),
                         [("Demo.SystemClock.Now()", "heuristic")])

    def test_extension_method_matched_by_name(self):
        self.assertEqual(self.targets("Program.<Main>$", "builder.Services.AddDemo"),
                         [("Demo.DemoServices.AddDemo(IServiceCollection)", "heuristic")])

    # ---- unresolved: the parsed code ends here ----------------------------------------------

    def test_more_than_three_implementations_is_unresolved(self):
        [edge] = self.edges(DESCRIBE, "_store.Save")
        self.assertEqual((edge.callee_id, edge.resolution), (None, "unresolved"))
        self.assertEqual(edge.reason, "`_store` is IStore; 4 implementations")

    def test_types_outside_the_parsed_code(self):
        for text, reason in (("Parser.GetDefault", "Parser is not in the parsed code"),
                             ("Task.Run", "Task is not in the parsed code")):
            [edge] = self.edges(DESCRIBE, text)
            self.assertEqual((edge.callee_id, edge.resolution, edge.reason), (None, "unresolved", reason))

    def test_refs_that_name_no_method_get_no_edge(self):
        source = b"""class C {
    int Count;
    void M() { Use(Count); Use(Color.Red); Task.Run(Work); }
    void Work() { }
    void Use(object o) { }
}"""
        ex = extract({"C.cs": source})
        refs = {c.id: c.name for c in ex.call_sites if c.kind == "ref"}
        self.assertEqual(sorted(refs.values()), ["Count", "Red", "Work"])  # all three are candidates
        ref_edges = [e for e in resolve(ex).edges if e.call_site_id in refs]
        self.assertEqual([e.callee_id for e in ref_edges], ["C.Work()"])  # a field and an enum value drop out

    def test_reasons_found_on_a_real_repository(self):  # shapes the uap-csharp run turned up
        source = b"""public static class Ext { public static void Log(this object o) { } }
class C {
    void M(Func<string, string> selector, string[] parts) {
        selector("a");
        string.Join(",", parts);
        typeof(C).Assembly.GetName();
        this.Log();
    }
}"""
        ex = extract({"C.cs": source})
        res = resolve(ex)
        by_text = {c.callee_text: [e for e in res.edges if e.call_site_id == c.id] for c in ex.call_sites}
        self.assertEqual(by_text["selector"][0].reason, "`selector` is a Func<string,string> delegate, set elsewhere")
        self.assertEqual(by_text["string.Join"][0].reason, "string is not in the parsed code")
        self.assertEqual(by_text["typeof(C).Assembly.GetName"][0].reason,
                         "`typeof(C).Assembly` goes through Type, which is not in the parsed code")
        self.assertEqual([(e.callee_id, e.resolution) for e in by_text["this.Log"]],
                         [("Ext.Log(object)", "resolved")])

    def test_library_code_resolves_once_merged(self):
        library = extract({"UAParser/Parser.cs": LIBRARY}, origin="library", package="UAParser@3.1.47")
        merged = Extraction.merged(self.ex, library)
        site = next(c for c in merged.call_sites if c.callee_text == "Parser.GetDefault")
        edges = [e for e in resolve(merged).edges if e.call_site_id == site.id]
        self.assertEqual([(e.callee_id, e.resolution) for e in edges], [("UAParser.Parser.GetDefault()", "resolved")])

    # ---- DI and entry points ----------------------------------------------------------------

    def test_registrations(self):
        self.assertEqual([(r.service, r.implementation, r.lifetime) for r in self.res.registrations], [
            ("IUserInfo", "UserInfoService", "scoped"),
            ("IClock", "SystemClock", "scoped"),
            ("ReportCache", "ReportCache", "singleton"),
            ("IConnectionMultiplexer", None, "singleton"),  # an instance: nothing to read
            ("Worker", "Worker", "singleton"),
        ])
        first = self.res.registrations[0]
        self.assertEqual((first.service_id, first.implementation_id), ("Demo.IUserInfo", "Demo.UserInfoService"))
        self.assertIsNone(self.res.registrations[3].service_id)

    def test_entry_points(self):
        self.assertEqual(self.res.entry_points, {
            "Program.<Main>$": "main",
            HANDLER: "minimal-api",
            "Demo.UaController.Get(string)": "controller",
            "Demo.UaController.Clock(IServiceProvider)": "controller",
            "Demo.AdminController.Purge()": "controller",  # through BaseController : ControllerBase
            "Demo.Worker.ExecuteAsync(CancellationToken)": "hosted-service",
            "Demo.TimingMiddleware.InvokeAsync(HttpContext)": "middleware",
        })


class GraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ex = extract({"Program.cs": PROGRAM, "Demo.cs": DEMO})
        cls.res = resolve(cls.ex)
        cls.graph = build_graph(cls.ex.symbols, cls.ex.call_sites, cls.res.edges)

    def test_recursive_functions(self):
        expected = {"Demo.Math2.Fact(int)", "Demo.Math2.IsEven(int)", "Demo.Math2.IsOdd(int)"}
        self.assertEqual(recursive(self.graph), expected)
        self.assertTrue(all(self.graph.nodes[n]["recursive"] for n in expected))
        self.assertFalse(self.graph.nodes[DESCRIBE]["recursive"])

    def test_unresolved_calls_are_dead_ends(self):
        site = next(c for c in self.ex.call_sites if c.callee_text == "Parser.GetDefault")
        node = self.graph.nodes[f"?{site.id}"]
        self.assertEqual((node["kind"], node["name"]), ("unresolved", "Parser.GetDefault"))
        self.assertEqual(self.graph.out_degree(f"?{site.id}"), 0)

    def test_chain_to_the_nearest_entry_point(self):
        entries = self.res.entry_points
        self.assertEqual(chain_to_entry(self.graph, "Demo.Runner.Run()", entries),
                         ["Demo.AdminController.Purge()", "Demo.Runner.Run()"])
        self.assertEqual(chain_to_entry(self.graph, "Demo.UserInfoService.Refresh()", entries),
                         [HANDLER, DESCRIBE, "Demo.UserInfoService.Refresh()"])
        self.assertIsNone(chain_to_entry(self.graph, "Demo.Math2.Fact(int)", entries))  # a cycle, no entry

    def test_neighborhood(self):
        nodes = set(neighborhood(self.graph, DESCRIBE, depth=1))
        self.assertLessEqual({DESCRIBE, HANDLER, "Demo.UaController.Get(string)", "Demo.SystemClock.Now()",
                              "Demo.Runner.Run()"}, nodes)
        self.assertNotIn("Demo.AdminController.Purge()", nodes)  # calls Run, but is 2 steps from Describe
        self.assertNotIn("Program.<Main>$", nodes)  # MapGet registers the handler; it doesn't call it

    def test_project_view_hides_library_code(self):
        library = extract({"UAParser/Parser.cs": LIBRARY}, origin="library", package="UAParser@3.1.47")
        merged = Extraction.merged(self.ex, library)
        graph = build_graph(merged.symbols, merged.call_sites, resolve(merged).edges)
        self.assertIn("UAParser.Parser.GetDefault()", neighborhood(view(graph, "framework"), DESCRIBE, 1))
        self.assertNotIn("UAParser.Parser.GetDefault()", neighborhood(view(graph, "project"), DESCRIBE, 1))


if __name__ == "__main__":
    unittest.main()
