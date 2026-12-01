import json
import re
import tempfile
import unittest
from pathlib import Path

from workflow_contract import (
    assert_generated_ci_contract,
    assert_nuget_release_guards,
    assert_supported_workflow_actions,
    assert_validation_trigger_contract,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
GLOBAL_JSON = REPO_ROOT / "global.json"
VALIDATE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "validate.yml"
SPEC_VALIDATE_WORKFLOW = (
    REPO_ROOT / ".github" / "workflows" / "spec-validate.yml"
)
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"


class RepositoryWorkflowTests(unittest.TestCase):
    def test_dotnet_sdk_is_pinned_to_ten(self):
        sdk = json.loads(GLOBAL_JSON.read_text(encoding="utf-8"))["sdk"]

        self.assertEqual(sdk["version"], "10.0.100")
        self.assertEqual(sdk["rollForward"], "latestFeature")
        self.assertFalse(sdk["allowPrerelease"])

    def test_all_workflows_use_supported_external_actions(self):
        workflows = assert_supported_workflow_actions(REPO_ROOT)

        self.assertEqual(
            {path.relative_to(REPO_ROOT).as_posix() for path in workflows},
            {
                ".github/workflows/release.yml",
                ".github/workflows/spec-validate.yml",
                ".github/workflows/validate.yml",
                "TemplateRepo/.github/workflows/build.yml",
                "TemplateRepo/.github/workflows/discord.yml",
                "TemplateRepo/.github/workflows/release.yml",
                "TemplateRepo/.github/workflows/validate-pr.yml",
            },
        )

    def test_validation_workflow_trigger_contract(self):
        workflow = VALIDATE_WORKFLOW.read_text(encoding="utf-8")
        assert_validation_trigger_contract(workflow)

    def test_generated_ci_contract(self):
        assert_generated_ci_contract(
            REPO_ROOT / "TemplateRepo" / ".github" / "workflows"
        )

    def test_generated_ci_contract_accepts_explicit_contents_read_job_permissions(
        self,
    ):
        workflow_dir = REPO_ROOT / "TemplateRepo" / ".github" / "workflows"
        build = (workflow_dir / "build.yml").read_text(encoding="utf-8")
        pull_request = (workflow_dir / "validate-pr.yml").read_text(
            encoding="utf-8"
        )
        mutated_pull_request = pull_request.replace(
            "  formatting:\n    runs-on: windows-latest\n",
            "  formatting:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: windows-latest\n",
            1,
        )

        self.assertNotEqual(mutated_pull_request, pull_request)
        with tempfile.TemporaryDirectory() as directory:
            case_dir = Path(directory)
            (case_dir / "build.yml").write_text(build, encoding="utf-8")
            (case_dir / "validate-pr.yml").write_text(
                mutated_pull_request, encoding="utf-8"
            )
            assert_generated_ci_contract(case_dir)

    def test_generated_ci_contract_rejects_step_mapping_bypasses(self):
        workflow_dir = REPO_ROOT / "TemplateRepo" / ".github" / "workflows"
        build = (workflow_dir / "build.yml").read_text(encoding="utf-8")
        pull_request = (workflow_dir / "validate-pr.yml").read_text(
            encoding="utf-8"
        )
        checkout_step = (
            "      - name: Checkout Repository\n"
            "        uses: actions/checkout@v7\n"
        )
        setup_step = (
            "      - name: Setup .NET\n"
            "        uses: actions/setup-dotnet@v6\n"
            "        with:\n"
            "          dotnet-version: 10.0.x\n"
        )
        resolve_step = (
            "      - name: Resolve solution and project\n"
            "        run: |\n"
            "          $solutions = @(Get-ChildItem -LiteralPath . -Filter *.sln -File)\n"
            "          $projects = @(Get-ChildItem -LiteralPath . -Filter *.csproj -File)\n"
            "          if ($solutions.Count -ne 1 -or $projects.Count -ne 1) {\n"
            "            throw 'Expected exactly one solution and one root project.'\n"
            "          }\n"
            '          "SOLUTION=$($solutions[0].Name)" >> $env:GITHUB_ENV\n'
            '          "PROJECT=$($projects[0].Name)" >> $env:GITHUB_ENV\n'
        )
        restore_step = (
            "      - name: Restore\n"
            "        run: dotnet restore $env:SOLUTION\n"
        )
        invalid_cases = (
            (
                "step-level if",
                pull_request.replace(
                    "      - name: Build\n",
                    "      - name: Build\n        if: false\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "step-level continue-on-error",
                pull_request.replace(
                    "      - name: Test\n",
                    "      - name: Test\n        continue-on-error: true\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "step-level env",
                pull_request.replace(
                    restore_step,
                    "      - name: Restore\n"
                    "        env:\n"
                    "          SOLUTION: fake.sln\n"
                    "        run: dotnet restore $env:SOLUTION\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "step-level shell",
                pull_request.replace(
                    "      - name: Resolve solution and project\n"
                    "        run: |\n",
                    "      - name: Resolve solution and project\n"
                    "        shell: cmd\n"
                    "        run: |\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "unsupported with on command step",
                pull_request.replace(
                    "      - name: Build\n",
                    "      - name: Build\n"
                    "        with:\n"
                    "          configuration: Debug\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "unknown step control",
                pull_request.replace(
                    "      - name: Build\n",
                    "      - name: Build\n"
                    "        timeout-minutes: 5\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "run on checkout action",
                pull_request.replace(
                    checkout_step,
                    checkout_step + "        run: echo skipped\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "run on setup action",
                pull_request.replace(
                    setup_step,
                    setup_step + "        run: echo skipped\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "uses on command step",
                pull_request.replace(
                    "      - name: Build\n",
                    "      - name: Build\n"
                    "        uses: actions/setup-dotnet@v6\n",
                    1,
                ),
                "unsupported step control",
            ),
            (
                "checkout ref override",
                pull_request.replace(
                    checkout_step,
                    checkout_step
                    + "        with:\n"
                    "          ref: feature-branch\n",
                    1,
                ),
                "input override",
            ),
            (
                "checkout repository override",
                pull_request.replace(
                    checkout_step,
                    checkout_step
                    + "        with:\n"
                    "          repository: attacker/template\n",
                    1,
                ),
                "input override",
            ),
            (
                "checkout unrelated input",
                pull_request.replace(
                    checkout_step,
                    checkout_step
                    + "        with:\n"
                    "          submodules: true\n",
                    1,
                ),
                "input override",
            ),
            (
                "setup extra input",
                pull_request.replace(
                    setup_step,
                    setup_step.replace(
                        "          dotnet-version: 10.0.x\n",
                        "          dotnet-version: 10.0.x\n"
                        "          global-json-file: global.json\n",
                        1,
                    ),
                    1,
                ),
                "only dotnet-version",
            ),
            (
                "setup wrong dotnet version",
                pull_request.replace(
                    setup_step,
                    setup_step.replace("10.0.x", "9.0.x", 1),
                    1,
                ),
                r"must use \.NET 10\.0\.x",
            ),
            (
                "hollow setup action",
                pull_request.replace(
                    setup_step,
                    "      - name: Setup .NET\n"
                    "        run: Write-Host 'actions/setup-dotnet@v6 "
                    "dotnet-version: 10.0.x'\n",
                    1,
                ),
                r"must use actions/setup-dotnet@v6 exactly",
            ),
            (
                "hollow checkout action",
                pull_request.replace(
                    checkout_step,
                    "      - name: Checkout Repository\n"
                    "        run: Write-Host 'actions/checkout@v7'\n",
                    1,
                ),
                r"must use actions/checkout@v7 exactly",
            ),
            (
                "hollow solution resolution",
                pull_request.replace(
                    resolve_step,
                    "      - name: Resolve solution and project\n"
                    "        run: |\n"
                    "          Write-Host 'Expected exactly one solution and "
                    "one root project.'\n"
                    '          Write-Host "SOLUTION=$($solutions[0].Name)"\n'
                    '          Write-Host "PROJECT=$($projects[0].Name)"\n',
                    1,
                ),
                "exact solution and project resolution",
            ),
            (
                "incomplete solution resolution",
                pull_request.replace(
                    "          if ($solutions.Count -ne 1 -or "
                    "$projects.Count -ne 1) {\n",
                    "          if ($false) {\n",
                    1,
                ),
                "exact solution and project resolution",
            ),
            (
                "hollow restore",
                pull_request.replace(
                    restore_step,
                    "      - name: Restore\n"
                    "        run: Write-Host 'dotnet restore $env:SOLUTION'\n",
                    1,
                ),
                "exact restore command",
            ),
            (
                "duplicate step key",
                pull_request.replace(
                    "      - name: Build\n"
                    "        run: dotnet build $env:SOLUTION --configuration "
                    "Release --no-restore -p:DeployToGame=false\n",
                    "      - name: Build\n"
                    "        run: dotnet build $env:SOLUTION --configuration "
                    "Release --no-restore -p:DeployToGame=false\n"
                    "        run: dotnet build $env:SOLUTION --configuration "
                    "Release --no-restore -p:DeployToGame=false\n",
                    1,
                ),
                "duplicate",
            ),
            (
                "spaced release operation",
                pull_request.replace(
                    checkout_step,
                    checkout_step
                    + "        run: gh    release create validation\n",
                    1,
                ),
                "release operation",
            ),
            (
                "spaced package publication",
                pull_request.replace(
                    checkout_step,
                    checkout_step
                    + "        run: dotnet    nuget    push\n",
                    1,
                ),
                "package publication",
            ),
        )

        for name, mutated, expected_error in invalid_cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as directory:
                self.assertNotEqual(mutated, pull_request, name)
                case_dir = Path(directory)
                (case_dir / "build.yml").write_text(build, encoding="utf-8")
                (case_dir / "validate-pr.yml").write_text(
                    mutated, encoding="utf-8"
                )
                with self.assertRaisesRegex(AssertionError, expected_error):
                    assert_generated_ci_contract(case_dir)

    def test_generated_ci_contract_rejects_defaults_bypasses(self):
        workflow_dir = REPO_ROOT / "TemplateRepo" / ".github" / "workflows"
        build = (workflow_dir / "build.yml").read_text(encoding="utf-8")
        pull_request = (workflow_dir / "validate-pr.yml").read_text(
            encoding="utf-8"
        )
        canonical_defaults = (
            "defaults:\n"
            "  run:\n"
            "    shell: pwsh\n"
        )
        invalid_cases = (
            (
                "defaults shell changed",
                build,
                pull_request.replace(
                    canonical_defaults,
                    "defaults:\n  run:\n    shell: cmd\n",
                    1,
                ),
                r"defaults\.run\.shell must be pwsh",
            ),
            (
                "defaults working directory",
                build,
                pull_request.replace(
                    "  run:\n    shell: pwsh\n",
                    "  run:\n    shell: pwsh\n    working-directory: .\n",
                    1,
                ),
                r"defaults\.run must declare only shell",
            ),
            (
                "defaults unknown run key",
                build,
                pull_request.replace(
                    "  run:\n    shell: pwsh\n",
                    "  run:\n    shell: pwsh\n    env:\n      CI: true\n",
                    1,
                ),
                r"defaults\.run must declare only shell",
            ),
            (
                "defaults unknown key",
                build,
                pull_request.replace(
                    canonical_defaults,
                    "defaults:\n"
                    "  run:\n"
                    "    shell: pwsh\n"
                    "  env:\n"
                    "    CI: true\n",
                    1,
                ),
                r"defaults must declare only run",
            ),
            (
                "missing defaults",
                build,
                pull_request.replace(canonical_defaults, "", 1),
                "one top-level defaults block",
            ),
            (
                "inline defaults run",
                build,
                pull_request.replace(
                    canonical_defaults,
                    "defaults:\n  run: {shell: pwsh}\n",
                    1,
                ),
                r"defaults\.run must be a mapping",
            ),
            (
                "unknown top-level key",
                build,
                pull_request.replace(
                    "jobs:\n",
                    "concurrency:\n  group: pr\njobs:\n",
                    1,
                ),
                "Unsupported top-level key: concurrency",
            ),
            (
                "build defaults shell changed",
                build.replace(
                    canonical_defaults,
                    "defaults:\n  run:\n    shell: cmd\n",
                    1,
                ),
                pull_request,
                r"defaults\.run\.shell must be pwsh",
            ),
        )

        for name, build_text, pull_request_text, expected_error in invalid_cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as directory:
                self.assertNotEqual(
                    (build_text, pull_request_text), (build, pull_request), name
                )
                case_dir = Path(directory)
                (case_dir / "build.yml").write_text(
                    build_text, encoding="utf-8"
                )
                (case_dir / "validate-pr.yml").write_text(
                    pull_request_text, encoding="utf-8"
                )
                with self.assertRaisesRegex(AssertionError, expected_error):
                    assert_generated_ci_contract(case_dir)

    def test_generated_ci_contract_rejects_unsafe_variants(self):
        workflow_dir = REPO_ROOT / "TemplateRepo" / ".github" / "workflows"
        build = (workflow_dir / "build.yml").read_text(encoding="utf-8")
        pull_request = (workflow_dir / "validate-pr.yml").read_text(
            encoding="utf-8"
        )
        invalid_cases = (
            (
                "unexpected display name",
                pull_request.replace(
                    "name: Validate Pull Request",
                    "name: Validate",
                    1,
                ),
                "must be named Validate Pull Request",
            ),
            (
                "privileged event",
                pull_request.replace(
                    "  pull_request:\n", "  pull_request_target:\n", 1
                ),
                "privileged pull-request event",
            ),
            (
                "branch filter",
                pull_request.replace(
                    "    types: [opened, synchronize, reopened]\n",
                    "    branches: [main]\n"
                    "    types: [opened, synchronize, reopened]\n",
                    1,
                ),
                "only explicit event types",
            ),
            (
                "path filter",
                pull_request.replace(
                    "    types: [opened, synchronize, reopened]\n",
                    "    paths: [src/**]\n"
                    "    types: [opened, synchronize, reopened]\n",
                    1,
                ),
                "only explicit event types",
            ),
            (
                "ignore filter",
                pull_request.replace(
                    "    types: [opened, synchronize, reopened]\n",
                    "    paths-ignore: [docs/**]\n"
                    "    types: [opened, synchronize, reopened]\n",
                    1,
                ),
                "only explicit event types",
            ),
            (
                "quoted branch filter",
                pull_request.replace(
                    "    types: [opened, synchronize, reopened]\n",
                    '    "branches": [main]\n'
                    "    types: [opened, synchronize, reopened]\n",
                    1,
                ),
                "Unsupported YAML mapping key",
            ),
            (
                "quoted path filter",
                pull_request.replace(
                    "    types: [opened, synchronize, reopened]\n",
                    '    "paths": [src/**]\n'
                    "    types: [opened, synchronize, reopened]\n",
                    1,
                ),
                "Unsupported YAML mapping key",
            ),
            (
                "quoted ignore filter",
                pull_request.replace(
                    "    types: [opened, synchronize, reopened]\n",
                    '    "paths-ignore": [docs/**]\n'
                    "    types: [opened, synchronize, reopened]\n",
                    1,
                ),
                "Unsupported YAML mapping key",
            ),
            (
                "quoted job dependency",
                pull_request.replace(
                    "  formatting:\n",
                    '  formatting:\n    "needs": build-and-test\n',
                    1,
                ),
                "Unsupported YAML mapping key",
            ),
            (
                "quoted job permissions",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    '    "permissions":\n'
                    "      contents: write\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "Unsupported YAML mapping key",
            ),
            (
                "quoted top-level permissions",
                pull_request
                + '\n"permissions":\n'
                "  contents: write\n",
                "Unsupported YAML top-level mapping key",
            ),
            (
                "missing event",
                pull_request.replace(
                    "[opened, synchronize, reopened]",
                    "[opened, synchronize]",
                    1,
                ),
                "opened, synchronize, and reopened",
            ),
            (
                "draft exclusion",
                pull_request.replace(
                    "  build-and-test:\n    runs-on: windows-latest\n",
                    "  build-and-test:\n"
                    "    if: ${{ !github.event.pull_request.draft }}\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "must not condition on draft state",
            ),
            (
                "skipped build job",
                pull_request.replace(
                    "  build-and-test:\n    runs-on: windows-latest\n",
                    "  build-and-test:\n"
                    "    if: false\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "job contains unsupported key",
            ),
            (
                "skipped formatting job",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    "    if: false\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "job contains unsupported key",
            ),
            (
                "job environment override",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    "    env:\n"
                    "      CI: true\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "job contains unsupported key",
            ),
            (
                "job reusable workflow call",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    "    uses: actions/checkout@v7\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "job contains unsupported key",
            ),
            (
                "unknown job key",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    "    timeout-minutes: 10\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "job contains unsupported key",
            ),
            (
                "workflow write permission",
                pull_request.replace(
                    "  contents: read\n", "  contents: write\n", 1
                ),
                "permissions",
            ),
            (
                "job write permission",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    "    permissions:\n"
                    "      contents: write\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "Job permissions must grant exactly contents: read",
            ),
            (
                "job actions read permission",
                pull_request.rstrip()
                + "\n\n"
                + "    permissions:\n"
                + "      actions: read\n",
                "Job permissions must grant exactly contents: read",
            ),
            (
                "job additional read permission",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n",
                    "  formatting:\n"
                    "    permissions:\n"
                    "      contents: read\n"
                    "      packages: read\n"
                    "    runs-on: windows-latest\n",
                    1,
                ),
                "Job permissions must grant exactly contents: read",
            ),
            (
                "secret reference",
                pull_request.replace(
                    "run: dotnet test $env:SOLUTION --configuration Release "
                    "--no-build",
                    "run: echo ${{ secrets.TOKEN }}",
                    1,
                ),
                "must not reference secrets",
            ),
            (
                "deployment enabling",
                pull_request.replace(
                    "-p:DeployToGame=false", "-p:DeployToGame=true", 1
                ),
                "must disable game deployment",
            ),
            (
                "cross-workflow dependency",
                pull_request.replace(
                    "  pull_request:\n", "  workflow_run:\n", 1
                ),
                "cross-workflow dependency",
            ),
            (
                "artifact download",
                pull_request.replace(
                    "      - name: Test\n",
                    "      - uses: actions/download-artifact@v4\n"
                    "        with:\n"
                    "          name: generated\n"
                    "      - name: Test\n",
                    1,
                ),
                "artifact download",
            ),
            (
                "artifact upload",
                pull_request.replace(
                    "      - name: Test\n",
                    "      - uses: actions/upload-artifact@v4\n"
                    "        with:\n"
                    "          name: generated\n"
                    "          path: publish\n"
                    "      - name: Test\n",
                    1,
                ),
                "artifact upload",
            ),
            (
                "publishing operation",
                pull_request.replace(
                    "run: dotnet test $env:SOLUTION --configuration Release "
                    "--no-build",
                    "run: gh release create validation",
                    1,
                ),
                "release operation",
            ),
            (
                "single job",
                pull_request.split("\n  formatting:\n", 1)[0],
                "exactly build-and-test and formatting",
            ),
            (
                "needs relationship",
                pull_request.replace(
                    "  formatting:\n",
                    "  formatting:\n    needs: build-and-test\n",
                    1,
                ),
                "jobs must remain independent",
            ),
            (
                "step in wrong job",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n    steps:\n",
                    "  formatting:\n"
                    "    runs-on: windows-latest\n"
                    "    steps:\n"
                    "      - name: Test\n"
                    "        run: dotnet test $env:SOLUTION --configuration Release "
                    "--no-build\n",
                    1,
                ),
                "formatting steps must be exactly",
            ),
            (
                "unnamed step in wrong job",
                pull_request.replace(
                    "  formatting:\n    runs-on: windows-latest\n    steps:\n",
                    "  formatting:\n"
                    "    runs-on: windows-latest\n"
                    "    steps:\n"
                    "      - run: dotnet test $env:SOLUTION --configuration "
                    "Release --no-build\n",
                    1,
                ),
                "Workflow steps must be named",
            ),
            (
                "block-form unnamed step before checkout",
                pull_request.replace(
                    "      - name: Checkout Repository\n",
                    "      -\n"
                    "        name: Injected\n"
                    "        run: Write-Host injected\n"
                    "      - name: Checkout Repository\n",
                    1,
                ),
                "Workflow steps must be named",
            ),
            (
                "empty-name step before checkout",
                pull_request.replace(
                    "      - name: Checkout Repository\n",
                    "      - name:\n"
                    "        run: Write-Host injected\n"
                    "      - name: Checkout Repository\n",
                    1,
                ),
                "Workflow steps must be named",
            ),
            (
                "whitespace-name step before checkout",
                pull_request.replace(
                    "      - name: Checkout Repository\n",
                    "      - name:   \n"
                    "        run: Write-Host injected\n"
                    "      - name: Checkout Repository\n",
                    1,
                ),
                "Workflow steps must be named",
            ),
            (
                "content outside a named step",
                pull_request.replace(
                    "      - name: Checkout Repository\n",
                    "      injected: true\n"
                    "      - name: Checkout Repository\n",
                    1,
                ),
                "Workflow steps contain content outside a named step",
            ),
        )

        for name, pull_request_text, expected_error in invalid_cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as directory:
                self.assertNotEqual(pull_request_text, pull_request, name)
                case_dir = Path(directory)
                (case_dir / "build.yml").write_text(
                    build, encoding="utf-8"
                )
                (case_dir / "validate-pr.yml").write_text(
                    pull_request_text, encoding="utf-8"
                )
                with self.assertRaisesRegex(AssertionError, expected_error):
                    assert_generated_ci_contract(case_dir)

        build_cases = (
            (
                "build pull request trigger",
                build.replace(
                    "on:\n  push:\n",
                    "on:\n"
                    "  pull_request:\n"
                    "    branches: [main]\n"
                    "  push:\n",
                    1,
                ),
                "one main-only push trigger",
            ),
            (
                "build loses tests",
                build.split("      - name: Test\n", 1)[0],
                "validate steps must be exactly",
            ),
            (
                "build loses release configuration",
                build.replace(
                    "dotnet build $env:SOLUTION --configuration Release "
                    "--no-restore -p:DeployToGame=false",
                    "dotnet build $env:SOLUTION --no-restore "
                    "-p:DeployToGame=false",
                    1,
                ),
                "Release build command",
            ),
            (
                "build loses no-restore",
                build.replace(
                    "dotnet build $env:SOLUTION --configuration Release "
                    "--no-restore -p:DeployToGame=false",
                    "dotnet build $env:SOLUTION --configuration Release "
                    "-p:DeployToGame=false",
                    1,
                ),
                "Release build command",
            ),
            (
                "build loses deployment disabling",
                build.replace(
                    "dotnet build $env:SOLUTION --configuration Release "
                    "--no-restore -p:DeployToGame=false",
                    "dotnet build $env:SOLUTION --configuration Release "
                    "--no-restore",
                    1,
                ),
                "Release build command",
            ),
            (
                "test loses release configuration",
                build.replace(
                    "dotnet test $env:SOLUTION --configuration Release "
                    "--no-build",
                    "dotnet test $env:SOLUTION --no-build",
                    1,
                ),
                "Release test command",
            ),
            (
                "test loses no-build",
                build.replace(
                    "dotnet test $env:SOLUTION --configuration Release "
                    "--no-build",
                    "dotnet test $env:SOLUTION --configuration Release",
                    1,
                ),
                "Release test command",
            ),
            (
                "weakened crlf command",
                build.replace(
                    "run: ./scripts/check-crlf.ps1",
                    "run: ./scripts/check-crlf.ps1 -Skip",
                    1,
                ),
                "CRLF enforcement command",
            ),
            (
                "whitespace loses no-restore",
                build.replace(
                    "dotnet format whitespace $env:SOLUTION --no-restore "
                    "--verify-no-changes",
                    "dotnet format whitespace $env:SOLUTION "
                    "--verify-no-changes",
                    1,
                ),
                "whitespace verification command",
            ),
            (
                "style loses severity",
                build.replace("--severity warn", "", 1),
                "style verification command",
            ),
            (
                "whitespace loses verify-no-changes",
                build.replace(
                    "--no-restore --verify-no-changes",
                    "--no-restore",
                    1,
                ),
                "whitespace verification command",
            ),
            (
                "style loses no-restore",
                build.replace(
                    "dotnet format style $env:SOLUTION --no-restore "
                    "--severity warn --verify-no-changes",
                    "dotnet format style $env:SOLUTION "
                    "--severity warn --verify-no-changes",
                    1,
                ),
                "style verification command",
            ),
            (
                "style loses verify-no-changes",
                build.replace(
                    "--severity warn --verify-no-changes",
                    "--severity warn",
                    1,
                ),
                "style verification command",
            ),
        )
        for name, build_text, expected_error in build_cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as directory:
                case_dir = Path(directory)
                (case_dir / "build.yml").write_text(
                    build_text, encoding="utf-8"
                )
                (case_dir / "validate-pr.yml").write_text(
                    pull_request, encoding="utf-8"
                )
                with self.assertRaisesRegex(AssertionError, expected_error):
                    assert_generated_ci_contract(case_dir)

    def test_validation_workflow_trigger_contract_rejects_bad_branches(self):
        workflow = (
            "on:\n"
            "  pull_request:\n"
            "    branches: [main, test-ci]\n"
            "  push:\n"
            "    branches:\n"
            "      - main\n"
            "      - test-ci\n"
            "jobs:\n"
        )
        assert_validation_trigger_contract(workflow)
        invalid_branch_lists = (
            "    branches: [main]",
            "    branches: [main, test-ci, release]",
            '    branches: [main, "test-ci]',
            "    branches:\n"
            "      - main\n"
            "      - test-ci\n"
            "\n"
            "      - release",
            "    branches:\n"
            "      - main\n"
            "      # comments do not end the branch block\n"
            "      - test-ci\n"
            "      - release",
        )

        for event, valid_branch_list in (
            ("pull_request", "    branches: [main, test-ci]\n"),
            ("push", "    branches:\n      - main\n      - test-ci\n"),
        ):
            for invalid_branch_list in invalid_branch_lists:
                with self.subTest(event=event, branches=invalid_branch_list):
                    invalid_workflow = workflow.replace(
                        valid_branch_list,
                        invalid_branch_list + "\n",
                        1,
                    )
                    with self.assertRaises(AssertionError):
                        assert_validation_trigger_contract(invalid_workflow)

        for event, valid_branch_list in (
            ("pull_request", "    branches: [main, test-ci]\n"),
            ("push", "    branches:\n      - main\n      - test-ci\n"),
        ):
            with self.subTest(event=event, branches="spaced block"):
                spaced_workflow = workflow.replace(
                    valid_branch_list,
                    "    branches:\n"
                    "      - main\n"
                    "\n"
                    "      # a comment inside the list\n"
                    "      - test-ci\n",
                    1,
                )
                assert_validation_trigger_contract(spaced_workflow)

        comment_cases = (
            ("zero", "# zero-indent comment"),
            ("two", "  # two-space comment"),
            ("four", "    # four-space comment"),
            ("six", "      # six-space comment"),
        )
        for name, comment in comment_cases:
            with self.subTest(comment=name, branches="extra after comment"):
                commented_workflow = workflow.replace(
                    "    branches:\n      - main\n      - test-ci\n",
                    "    branches:\n"
                    "      - main\n"
                    f"{comment}\n"
                    "      - test-ci\n"
                    "      - release\n",
                    1,
                )
                with self.assertRaises(AssertionError):
                    assert_validation_trigger_contract(commented_workflow)

        assert_validation_trigger_contract(
            "on:\n"
            "# zero-space comment\n"
            "  pull_request:\n"
            "  # two-space comment\n"
            "    branches: [main, test-ci]\n"
            "  push:\n"
            "  # two-space comment\n"
            "    branches:\n"
            "    # four-space comment\n"
            "      - main\n"
            "      # six-space comment\n"
            "      - test-ci\n"
            "jobs:\n"
        )

    def test_action_contract_rejects_unknown_and_ignores_local_workflows(self):
        artifacts = REPO_ROOT / "tmp"
        artifacts.mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(dir=artifacts))
        workflow_dir = root / ".github" / "workflows"
        workflow_dir.mkdir(parents=True)
        workflow = workflow_dir / "contract.yml"
        workflow.write_text(
            "jobs:\n  test:\n    steps:\n      - uses: example/action@v1\n",
            encoding="utf-8",
        )

        with self.assertRaisesRegex(
            AssertionError, "unsupported external action example/action@v1"
        ):
            assert_supported_workflow_actions(root)

        workflow.write_text(
            "jobs:\n  test:\n    uses: ./.github/workflows/reusable.yml\n",
            encoding="utf-8",
        )
        self.assertEqual(
            assert_supported_workflow_actions(root),
            (workflow,),
        )

    def test_validation_workflow_contract(self):
        workflow = VALIDATE_WORKFLOW.read_text(encoding="utf-8")

        self.assertIn("workflow_call:", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("id-token: write", workflow)
        self.assertIn("Verify checkout HEAD matches event SHA", workflow)
        self.assertIn("git rev-parse HEAD", workflow)
        self.assertIn("$env:GITHUB_SHA", workflow)
        self.assertIn("windows-latest", workflow)
        self.assertIn("dotnet-version: 10.0.x", workflow)
        self.assertIn("python-version: 3.9", workflow)
        self.assertIn('BLAS1_DISPOSABLE_TEST_CONTEXT: "1"', workflow)
        self.assertIn("Check PATH isolation preflight", workflow)
        self.assertLess(
            workflow.index("Check PATH isolation preflight"),
            workflow.index("Download official template packages"),
        )
        self.assertIn("Download official template packages", workflow)
        self.assertNotIn("dotnet new install", workflow)
        self.assertIn("Blasphemous.Modding.Templates.1.4.1.nupkg", workflow)
        self.assertIn("Blasphemous.Modding.Templates.1.4.0.nupkg", workflow)
        self.assertIn("BLAS1_TEMPLATE_PACKAGE", workflow)
        self.assertIn("BLAS1_WRONG_TEMPLATE_PACKAGE", workflow)
        self.assertIn("python -m unittest discover -s tests -v", workflow)
        self.assertIn("Record validation evidence", workflow)
        self.assertIn("$env:GITHUB_RUN_ID", workflow)
        self.assertIn("$env:GITHUB_STEP_SUMMARY", workflow)
        self.assertLess(
            workflow.index("Checkout Repository"),
            workflow.index("Verify checkout HEAD matches event SHA"),
        )
        self.assertLess(
            workflow.index("Verify checkout HEAD matches event SHA"),
            workflow.index("Download official template packages"),
        )
        self.assertLess(
            workflow.index("Run tests"),
            workflow.index("Record validation evidence"),
        )

    def test_spec_validation_workflow_contract(self):
        workflow = SPEC_VALIDATE_WORKFLOW.read_text(encoding="utf-8")

        self.assertIn("push:", workflow)
        self.assertNotIn("pull_request:", workflow)
        self.assertIn('      - "spec-ci/**"', workflow)
        self.assertIn("uses: ./.github/workflows/validate.yml", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("id-token: write", workflow)
        self.assertNotIn("concurrency:", workflow)

    def test_release_workflow_contract(self):
        workflow = RELEASE_WORKFLOW.read_text(encoding="utf-8")

        self.assertIn('tags: ["**"]', workflow)
        self.assertIn("uses: ./.github/workflows/validate.yml", workflow)
        self.assertIn("needs: validate", workflow)
        self.assertIn("contents: read", workflow)
        self.assertEqual(workflow.count("id-token: write"), 1)
        self.assertNotIn("contents: write", workflow)
        self.assertIn("windows-latest", workflow)
        self.assertIn("dotnet-version: 10.0.x", workflow)
        self.assertIn("fetch-depth: 0", workflow)
        self.assertIn("git fetch --no-tags origin main", workflow)
        self.assertIn("git merge-base --is-ancestor", workflow)
        self.assertLess(
            workflow.index("git merge-base --is-ancestor"),
            workflow.index("dotnet pack"),
        )
        pattern = re.search(r"\$pattern = '([^']+)'", workflow).group(1)
        self.assertIsNotNone(re.fullmatch(pattern, "v1.2.3"))
        self.assertIsNotNone(re.fullmatch(pattern, "1.2.3-beta.1"))
        self.assertIsNotNone(re.fullmatch(pattern, "v1.2.3+build.7"))
        self.assertIsNone(re.fullmatch(pattern, "release-1.2.3"))
        self.assertIn(
            '"PACKAGE_VERSION=$($tag -creplace \'^v\', \'\')"',
            workflow,
        )
        self.assertIn("Blasphemous1.ModTest.Templates.csproj", workflow)
        self.assertIn("-p:PackageVersion=$env:PACKAGE_VERSION", workflow)
        self.assertIn("Blasphemous1.ModTest.Templates", workflow)
        self.assertIn("NUGET_USERNAME", workflow)

        publish_step = assert_nuget_release_guards(
            workflow, "Publish template package"
        )
        self.assertIn("--skip-duplicate", publish_step)
        self.assertNotIn("continue-on-error", workflow)
        self.assertNotIn("secrets.NUGET_API_KEY", workflow)
        self.assertNotIn("gh release", workflow)
        self.assertNotIn("actions/create-release", workflow)
        self.assertNotIn("actions/upload-release-asset", workflow)
        self.assertNotIn("softprops/action-gh-release", workflow)


if __name__ == "__main__":
    unittest.main()
