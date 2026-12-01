import re
from pathlib import Path


# Audited 2026-11-17: these action majors declare the Node 24 runtime.
SUPPORTED_EXTERNAL_ACTIONS = frozenset(
    {
        "actions/checkout@v7",
        "actions/setup-dotnet@v6",
        "actions/setup-python@v7",
        "NuGet/login@v1",
    }
)

BUILD_AND_TEST_STEPS = (
    "Checkout Repository",
    "Setup .NET",
    "Resolve solution and project",
    "Restore",
    "Build",
    "Test",
)
FORMATTING_STEPS = (
    "Checkout Repository",
    "Setup .NET",
    "Resolve solution and project",
    "Enforce CRLF for tracked C# files",
    "Restore",
    "Check formatting",
)


def _strip_yaml_comments(workflow):
    cleaned = []
    for line in workflow.splitlines():
        quote = None
        comment_at = None
        for index, character in enumerate(line):
            if character in {"'", '"'}:
                if index == 0 or line[index - 1] != "\\":
                    if quote is None:
                        quote = character
                    elif quote == character:
                        quote = None
            elif (
                character == "#"
                and quote is None
                and (index == 0 or line[index - 1].isspace())
            ):
                comment_at = index
                break
        cleaned.append(line if comment_at is None else line[:comment_at].rstrip())
    return "\n".join(cleaned)


def _top_level_block(workflow, key):
    blocks = re.findall(
        rf"(?ms)^{re.escape(key)}:[ \t]*(?:#[^\r\n]*)?\r?\n"
        r"(.*?)(?=^\S|\Z)",
        workflow,
    )
    if len(blocks) != 1:
        raise AssertionError(f"Workflow must contain one top-level {key} block.")
    return blocks[0]


def _top_level_scalar(workflow, key):
    values = re.findall(
        rf"(?m)^{re.escape(key)}:[ \t]*([^\r\n]+)$",
        workflow,
    )
    if len(values) != 1:
        raise AssertionError(f"Workflow must contain one top-level {key} value.")
    return values[0].strip()


def _mapping_blocks(block, indent):
    matches = list(
        re.finditer(
            rf"(?m)^ {{{indent}}}([A-Za-z0-9_-]+):[ \t]*(.*)$",
            block,
        )
    )
    result = {}
    for index, match in enumerate(matches):
        name = match.group(1)
        if name in result:
            raise AssertionError(f"Duplicate mapping key: {name}")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(block)
        result[name] = (match.group(2).strip(), block[match.end() : end])
    return result


def _sequence_value(inline_value, body, item_indent, label):
    if inline_value:
        if not (inline_value.startswith("[") and inline_value.endswith("]")):
            raise AssertionError(f"{label} must be a YAML sequence.")
        values = [value.strip() for value in inline_value[1:-1].split(",")]
    else:
        values = []
        for line in body.splitlines():
            if not line.strip():
                continue
            prefix = " " * item_indent
            if not line.startswith(prefix + "- "):
                raise AssertionError(f"{label} contains a malformed entry.")
            values.append(line[len(prefix) + 2 :].strip())
    parsed = []
    for value in values:
        if not value:
            continue
        if value[:1] in {"'", '"'}:
            if value[-1:] != value[:1]:
                raise AssertionError(f"{label} contains an unterminated string.")
            value = value[1:-1]
        parsed.append(value)
    return parsed


def _assert_read_only_permissions(workflow):
    permissions = _top_level_block(workflow, "permissions")
    values = _mapping_blocks(permissions, 2)
    if set(values) != {"contents"}:
        raise AssertionError("Workflow permissions must grant only contents.")
    if values["contents"][0] != "read" or values["contents"][1].strip():
        raise AssertionError("Workflow permissions must be contents: read.")


def _assert_job_permissions(job_body):
    job_values = _mapping_blocks(job_body, 4)
    if "permissions" not in job_values:
        return
    inline_value, body = job_values["permissions"]
    if inline_value:
        raise AssertionError("Job permissions must be a YAML mapping.")
    values = _mapping_blocks(body, 6)
    if not values or any(value != ("read", "") for value in values.values()):
        raise AssertionError("Job permissions must be read-only.")


def _assert_allowed_actions(workflow):
    for reference in re.findall(
        r"(?m)^\s*(?:-\s*)?uses:\s+([^\s#]+)",
        workflow,
    ):
        if reference.startswith("./"):
            raise AssertionError("Generated CI must not depend on another workflow.")
        if reference not in SUPPORTED_EXTERNAL_ACTIONS:
            raise AssertionError(f"Unsupported external action {reference}")


def _assert_no_forbidden_workflow_features(workflow):
    forbidden = {
        "pull_request_target": "privileged pull-request event",
        "workflow_run": "cross-workflow dependency",
        "actions/upload-artifact": "artifact upload",
        "actions/download-artifact": "artifact download",
        "gh release": "release operation",
        "dotnet nuget push": "package publication",
        "NuGet/login": "publishing credential",
    }
    lowered = workflow.casefold()
    for text, description in forbidden.items():
        if text.casefold() in lowered:
            raise AssertionError(f"Generated CI must not use {description}.")
    if re.search(r"(?i)\bsecrets(?:\.|\[|:)", workflow):
        raise AssertionError("Generated CI must not reference secrets.")
    if re.search(r"(?i)-p:DeployToGame=(?!false\b)\S+", workflow):
        raise AssertionError("Generated CI must disable game deployment.")
    if "draft" in lowered:
        raise AssertionError("Generated CI must not condition on draft state.")
    if re.search(r"(?m)^\s*needs:", workflow):
        raise AssertionError("Generated CI jobs must remain independent.")


def _job_step_bodies(job_body):
    step_starts = list(re.finditer(r"(?m)^      - ", job_body))
    if any(
        match.end() != match.start() + 8
        or not job_body.startswith("name:", match.end())
        for match in step_starts
    ):
        raise AssertionError("Workflow steps must be named.")
    matches = list(re.finditer(r"(?m)^      - name: (.+)$", job_body))
    result = {}
    for index, match in enumerate(matches):
        name = match.group(1).strip()
        if name in result:
            raise AssertionError(f"Duplicate workflow step: {name}")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(job_body)
        result[name] = job_body[match.end() : end]
    return result


def _assert_steps(job_body, expected_steps, job_name):
    steps = _job_step_bodies(job_body)
    if tuple(steps) != expected_steps:
        raise AssertionError(
            f"{job_name} steps must be exactly {expected_steps!r}; "
            f"got {tuple(steps)!r}."
        )
    return steps


def _assert_common_step_commands(steps, job_name):
    if "actions/checkout@v7" not in steps["Checkout Repository"]:
        raise AssertionError(f"{job_name} must checkout the submitted revision.")
    setup = steps["Setup .NET"]
    if "actions/setup-dotnet@v6" not in setup or "dotnet-version: 10.0.x" not in setup:
        raise AssertionError(f"{job_name} must use the supported .NET 10 setup.")
    resolve = steps["Resolve solution and project"]
    for marker in (
        "Expected exactly one solution and one root project.",
        "SOLUTION=$($solutions[0].Name)",
        "PROJECT=$($projects[0].Name)",
    ):
        if marker not in resolve:
            raise AssertionError(f"{job_name} lost solution/project resolution.")
    if "dotnet restore $env:SOLUTION" not in steps["Restore"]:
        raise AssertionError(f"{job_name} must restore the generated solution.")


def _assert_pull_request_workflow(workflow):
    if _top_level_scalar(workflow, "name") != "Validate Pull Request":
        raise AssertionError(
            "Generated pull-request workflow must be named Validate Pull Request."
        )
    _assert_read_only_permissions(workflow)
    _assert_no_forbidden_workflow_features(workflow)
    _assert_allowed_actions(workflow)

    on_block = _top_level_block(workflow, "on")
    events = _mapping_blocks(on_block, 2)
    if set(events) != {"pull_request"}:
        raise AssertionError(
            "Validate Pull Request must have one pull_request trigger."
        )
    inline_value, event_body = events["pull_request"]
    if inline_value:
        raise AssertionError("pull_request trigger must declare explicit types.")
    event_values = _mapping_blocks(event_body, 4)
    if set(event_values) != {"types"}:
        raise AssertionError(
            "pull_request trigger must contain only explicit event types."
        )
    types_inline, types_body = event_values["types"]
    event_types = _sequence_value(types_inline, types_body, 6, "pull_request types")
    if event_types != ["opened", "synchronize", "reopened"]:
        raise AssertionError(
            "pull_request types must be opened, synchronize, and reopened."
        )

    jobs = _mapping_blocks(_top_level_block(workflow, "jobs"), 2)
    if set(jobs) != {"build-and-test", "formatting"}:
        raise AssertionError(
            "Validate Pull Request must contain exactly build-and-test and formatting."
        )

    for job_name in jobs:
        job_body = jobs[job_name][1]
        if "runs-on: windows-latest" not in job_body:
            raise AssertionError(f"{job_name} must run on windows-latest.")
        _assert_job_permissions(job_body)

    build_steps = _assert_steps(
        jobs["build-and-test"][1], BUILD_AND_TEST_STEPS, "build-and-test"
    )
    _assert_common_step_commands(build_steps, "build-and-test")
    build = build_steps["Build"]
    for marker in (
        "dotnet build $env:SOLUTION",
        "--configuration Release",
        "--no-restore",
        "-p:DeployToGame=false",
    ):
        if marker not in build:
            raise AssertionError("build-and-test must use the Release build contract.")
    test = build_steps["Test"]
    if (
        "dotnet test $env:SOLUTION" not in test
        or "--configuration Release" not in test
        or "--no-build" not in test
    ):
        raise AssertionError("build-and-test must run the Automated Test Project.")

    formatting_steps = _assert_steps(
        jobs["formatting"][1], FORMATTING_STEPS, "formatting"
    )
    _assert_common_step_commands(formatting_steps, "formatting")
    crlf_step = formatting_steps["Enforce CRLF for tracked C# files"]
    if "./scripts/check-crlf.ps1" not in crlf_step:
        raise AssertionError("formatting must enforce CRLF for tracked C# files.")
    formatting = formatting_steps["Check formatting"]
    for marker in (
        "dotnet format whitespace $env:SOLUTION --no-restore --verify-no-changes",
        "dotnet format style $env:SOLUTION --no-restore --severity warn "
        "--verify-no-changes",
    ):
        if marker not in formatting:
            raise AssertionError("formatting must verify whitespace and style.")


def _assert_build_workflow(workflow):
    if _top_level_scalar(workflow, "name") != "Build":
        raise AssertionError("Generated push workflow must be named Build.")
    _assert_read_only_permissions(workflow)
    _assert_allowed_actions(workflow)

    on_block = _top_level_block(workflow, "on")
    events = _mapping_blocks(on_block, 2)
    if set(events) != {"push"}:
        raise AssertionError("Build must have one main-only push trigger.")
    inline_value, push_body = events["push"]
    if inline_value:
        raise AssertionError("Build push trigger must declare its branch filter.")
    push_values = _mapping_blocks(push_body, 4)
    if set(push_values) != {"branches"}:
        raise AssertionError("Build push trigger must declare only its branches.")
    branches_inline, branches_body = push_values["branches"]
    branches = _sequence_value(branches_inline, branches_body, 6, "push branches")
    if branches != ["main"]:
        raise AssertionError("Build must push-validate main only.")

    jobs = _mapping_blocks(_top_level_block(workflow, "jobs"), 2)
    if set(jobs) != {"validate"}:
        raise AssertionError("Build must retain its single validate job.")
    steps = _assert_steps(
        jobs["validate"][1],
        (
            "Checkout Repository",
            "Setup .NET",
            "Resolve solution and project",
            "Enforce CRLF for tracked C# files",
            "Restore",
            "Build",
            "Test",
            "Check formatting",
        ),
        "validate",
    )
    if "dotnet build $env:SOLUTION" not in steps["Build"]:
        raise AssertionError("Build lost its Release build.")
    if "-p:DeployToGame=false" not in steps["Build"]:
        raise AssertionError("Build must disable game deployment.")
    if "dotnet test $env:SOLUTION" not in steps["Test"]:
        raise AssertionError("Build lost its test execution.")
    if "./scripts/check-crlf.ps1" not in steps["Enforce CRLF for tracked C# files"]:
        raise AssertionError("Build lost CRLF enforcement.")
    if "dotnet format whitespace" not in steps["Check formatting"]:
        raise AssertionError("Build lost formatting verification.")


def assert_generated_ci_contract(workflow_dir):
    directory = Path(workflow_dir)
    build_path = directory / "build.yml"
    pull_request_path = directory / "validate-pr.yml"
    if not build_path.is_file() or not pull_request_path.is_file():
        raise AssertionError(
            "Generated CI requires build.yml and validate-pr.yml."
        )
    build = _strip_yaml_comments(build_path.read_text(encoding="utf-8"))
    pull_request = _strip_yaml_comments(
        pull_request_path.read_text(encoding="utf-8")
    )
    _assert_build_workflow(build)
    _assert_pull_request_workflow(pull_request)
    return build_path, pull_request_path


def assert_supported_workflow_actions(repository_root):
    root = Path(repository_root)
    workflow_paths = []
    for relative_directory in (
        Path(".github") / "workflows",
        Path("TemplateRepo") / ".github" / "workflows",
    ):
        directory = root / relative_directory
        if not directory.is_dir():
            continue
        workflow_paths.extend(
            path
            for path in sorted(directory.iterdir())
            if path.is_file() and path.suffix in {".yml", ".yaml"}
        )

    for path in workflow_paths:
        workflow = path.read_text(encoding="utf-8")
        for reference in re.findall(
            r"(?m)^\s*(?:-\s*)?uses:\s+([^\s#]+)",
            workflow,
        ):
            if reference.startswith("./"):
                continue
            if reference not in SUPPORTED_EXTERNAL_ACTIONS:
                raise AssertionError(
                    f"{path}: unsupported external action {reference}"
                )
    return tuple(workflow_paths)


def workflow_step(workflow, name):
    match = re.search(
        rf"(?ms)^      - name: {re.escape(name)}\n(.*?)(?=^      - name: |\Z)",
        workflow,
    )
    if not match:
        raise AssertionError(f"Workflow step not found: {name}")
    return match.group(1)


def assert_validation_trigger_contract(workflow):
    structural_workflow = "\n".join(
        "" if line.lstrip().startswith("#") else line
        for line in workflow.splitlines()
    )
    on_blocks = re.findall(
        r"(?ms)^on:[ \t]*\r?\n(.*?)(?=^\S|\Z)",
        structural_workflow,
    )
    if len(on_blocks) != 1:
        raise AssertionError("Workflow must contain one top-level on block.")

    for event in ("pull_request", "push"):
        sections = re.findall(
            rf"(?ms)^  {event}:[ \t]*\r?\n(.*?)(?=^  \S|\Z)",
            on_blocks[0],
        )
        if len(sections) != 1:
            raise AssertionError(f"Workflow must contain one on.{event} trigger.")

        inline_lists = re.findall(
            r"(?m)^    branches:[ \t]*\[([^\]\r\n]*)\][ \t]*(?:#[^\r\n]*)?$",
            sections[0],
        )
        block_lists = re.findall(
            r"(?ms)^    branches:[ \t]*(?:#[^\r\n]*)?\r?\n"
            r"(.*?)(?=^    \S|\Z)",
            sections[0],
        )
        if len(inline_lists) + len(block_lists) != 1:
            raise AssertionError(f"on.{event} must contain one branch list.")

        if inline_lists:
            values = inline_lists[0].split(",")
        else:
            values = []
            for line in block_lists[0].splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if not line.startswith("      - "):
                    raise AssertionError(
                        f"on.{event} branch list contains a malformed entry."
                    )
                values.append(line[8:])
        if inline_lists and values[-1].strip() == "":
            values.pop()
        branches = []
        for value in values:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
            if value[:1] in {"'", '"'} and value[-1:] == value[:1]:
                value = value[1:-1]
            branches.append(value)
        if len(branches) != 2 or set(branches) != {"main", "test-ci"}:
            raise AssertionError(
                f"on.{event} must target exactly main and test-ci; got {branches!r}."
            )


def assert_nuget_release_guards(workflow, publish_name="Publish NuGet package"):
    warning_step = workflow_step(workflow, "Warn when NuGet username is missing")
    login_step = workflow_step(workflow, "NuGet login")
    publish_step = workflow_step(workflow, publish_name)

    if "if: env.NUGET_USERNAME == ''" not in warning_step:
        raise AssertionError("The missing-username warning step lost its guard.")
    if "if: env.NUGET_USERNAME != ''" in warning_step:
        raise AssertionError("The warning step has the publish guard.")
    if "Write-Warning" not in warning_step:
        raise AssertionError("The warning step no longer warns.")

    if "if: env.NUGET_USERNAME != ''" not in login_step:
        raise AssertionError("The NuGet login step lost its guard.")
    if "if: env.NUGET_USERNAME == ''" in login_step:
        raise AssertionError("The login step has the missing-username guard.")
    if "id: nuget_login" not in login_step:
        raise AssertionError("The login step lost its id.")
    if "NuGet/login@v1" not in login_step:
        raise AssertionError("The login step no longer uses NuGet/login.")

    if "if: env.NUGET_USERNAME != ''" not in publish_step:
        raise AssertionError("The NuGet publish step lost its guard.")
    if "if: env.NUGET_USERNAME == ''" in publish_step:
        raise AssertionError("The publish step has the missing-username guard.")
    if "dotnet nuget push" not in publish_step:
        raise AssertionError("The publish step no longer pushes NuGet.")
    if "steps.nuget_login.outputs.NUGET_API_KEY" not in publish_step:
        raise AssertionError("The publish step lost the login output.")
    for swallowing in (
        "continue-on-error",
        "|| true",
        "2>$null",
        "-ErrorAction SilentlyContinue",
    ):
        if swallowing in publish_step:
            raise AssertionError(
                f"The NuGet publish step can swallow failures with {swallowing!r}."
            )
    return publish_step
