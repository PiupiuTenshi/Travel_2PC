"""Optional wire checks against unmodified files from Student 1 and 3.

Usage: python tests/check_peer_contracts.py <Sang checkout> <student3 checkout>
This test does not start a coordinator or run the destructive real.example.json.
"""
import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from rm_server import server
from rm_support import isolated_rm, check_db

# Compile only the original HTTP client with the .NET shared framework.
PROJECT = """<Project Sdk="Microsoft.NET.Sdk.Web">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <NuGetAudit>false</NuGetAudit>
  </PropertyGroup>
</Project>"""

PROBE = """
using Travel.Coordinator.Services;
var builder = Host.CreateApplicationBuilder();
builder.Services.AddHttpClient("RM", c => {
    c.BaseAddress = new Uri(args[0]);
    c.Timeout = TimeSpan.FromSeconds(2);
});
using var host = builder.Build();
var client = new ParticipantHttpClient(host.Services.GetRequiredService<IHttpClientFactory>());
var yes = Guid.Parse(args[1]);
var no = Guid.Parse(args[2]);
for (int i = 0; i < 2; ++i) {
    if (!await client.PrepareAsync("RM", yes) || await client.PrepareAsync("RM", no))
        throw new Exception("Unexpected vote");
    await client.CommitAsync("RM", yes);
    await client.AbortAsync("RM", no);
}
"""


async def stage_through_proxy(name, url, resource, yes, no):
    from chaos_injector.proxy import ChaosProxy
    from chaos_injector.rules import FaultRule, RuleEngine
    from chaos_injector.trace import Trace
    from travel_client.adapters import Sv2ResourceManagerAdapter
    from travel_client.contracts import TransientError

    rules = RuleEngine()
    rule = rules.add(FaultRule(action="drop_response", target=name,
                               path="/transactions/reserve", hold_ms=1500))
    proxy = ChaosProxy({name: (0, url)}, rules, Trace())
    await proxy.start()
    try:
        # The proxy has no public accessor for the OS-assigned listener.
        port = proxy._servers[0][0].servers[0].sockets[0].getsockname()[1]
        rm = Sv2ResourceManagerAdapter(name, f"http://127.0.0.1:{port}", 0.5)
        try:
            await rm.begin(yes)
            await rm.begin(no)
            try:
                await rm.reserve(yes, resource, 2)
            except TransientError as exc:
                assert "timeout" in str(exc) and rule.fired == 1
            else:
                raise AssertionError("Expected dropped reply")
            await rm.reserve(yes, resource, 2)
            assert await proxy.wait_idle()
        finally:
            await rm.aclose()
    finally:
        await proxy.stop()


def run(sang, student3):
    sys.path.insert(0, str(student3 / "student3_client_chaos"))
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    with TemporaryDirectory() as directory:
        root = Path(directory)
        shutil.copyfile(sang / "Travel.Coordinator/Services/ParticipantHttpClient.cs",
                        root / "ParticipantHttpClient.cs")
        (root / "Probe.csproj").write_text(PROJECT)
        (root / "Program.cs").write_text(PROBE)
        (root / "NuGet.Config").write_text(
            "<configuration><packageSources><clear/></packageSources></configuration>"
        )
        subprocess.run(["dotnet", "build", "--configfile", "NuGet.Config"], cwd=root, check=True)
        yes, no = str(uuid4()), str(uuid4())
        for name, resource in (("airline", "FL001"), ("hotel", "ROOM_STANDARD")):
            with isolated_rm(name) as tm, server(tm) as url:
                asyncio.run(stage_through_proxy(name, url, resource, yes, no))
                assert tm.get_transaction(yes)["status"] == "ACTIVE"
                with tm.get_connection() as db:
                    rows = db.execute("SELECT transaction_id, resource_id, quantity, status FROM reservations")
                    assert [tuple(row) for row in rows] == [(yes, resource, 2, "PENDING")]
                subprocess.run(["dotnet", "bin/Debug/net10.0/Probe.dll", url, yes, no],
                               cwd=root, check=True, timeout=30)
                assert tm.get_transaction(yes)["status"] == "COMMITTED"
                assert tm.get_transaction(no)["status"] == "ABORTED"
                assert sum(r["confirmed_capacity"] for r in tm.list_resources_with_availability()) == 2
                check_db(tm)
                print(f"PASS {name}: sv2-v1 lost reply + retry, C# YES/NO + COMMIT/ABORT repeated")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
