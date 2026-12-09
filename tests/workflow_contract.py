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
CHECKOUT_ACTION = "actions/checkout@v7"
SETUP_DOTNET_ACTION = "actions/setup-dotnet@v6"
DOTNET_VERSION = "10.0.x"
RESOLVE_COMMANDS = (
    "$solutions = @(Get-ChildItem -LiteralPath . -Filter *.sln -File)",
    "$projects = @(Get-ChildItem -LiteralPath . -Filter *.csproj -File)",
    "if ($solutions.Count -ne 1 -or $projects.Count -ne 1) {",
    "  throw 'Expected exactly one solution and one root project.'",
    "}",
    '"SOLUTION=$($solutions[0].Name)" >> $env:GITHUB_ENV',
    '"PROJECT=$($projects[0].Name)" >> $env:GITHUB_ENV',
)
RESTORE_COMMAND = "dotnet restore $env:SOLUTION"
RELEASE_BUILD_COMMAND = (
    "dotnet build $env:SOLUTION --configuration Release --no-restore "
    "-p:DeployToGame=false"
)
RELEASE_TEST_COMMAND = "dotnet test $env:SOLUTION --configuration Release --no-build"
CRLF_COMMAND = "./scripts/check-crlf.ps1"
WHITESPACE_COMMAND = (
    "dotnet format whitespace $env:SOLUTION --no-restore --verify-no-changes"
)
STYLE_COMMAND = (
    "dotnet format style $env:SOLUTION --no-restore --severity warn "
    "--verify-no-changes"
)
FORMATTING_COMMANDS = (
    WHITESPACE_COMMAND,
    "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
    STYLE_COMMAND,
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


def _assert_supported_top_level_keys(workflow):
    key_pattern = re.compile(r"^([A-Za-z0-9_-]+):(?:[ \t].*)?$")
    allowed_keys = {"name", "on", "permissions", "defaults", "jobs"}
    seen = set()
    for line in workflow.splitlines():
        if not line.strip() or line[0].isspace():
            continue
        match = key_pattern.match(line)
        if not match:
            raise AssertionError(
                f"Unsupported YAML top-level mapping key: {line.strip()}"
            )
        key = match.group(1)
        if key not in allowed_keys:
            raise AssertionError(f"Unsupported top-level key: {key}")
        if key in seen:
            raise AssertionError(f"Duplicate top-level key: {key}")
        seen.add(key)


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
    key_pattern = re.compile(
        rf"^ {{{indent}}}([A-Za-z0-9_-]+):[ \t]*(.*)$",
        re.MULTILINE,
    )
    for line in block.splitlines():
        if not line.strip():
            continue
        leading_spaces = len(line) - len(line.lstrip(" "))
        if leading_spaces < indent:
            raise AssertionError(
                f"Malformed YAML mapping block at indent {indent}: {line.strip()}"
            )
        if leading_spaces == indent and not key_pattern.match(line):
            raise AssertionError(
                f"Unsupported YAML mapping key at indent {indent}: {line.strip()}"
            )

    matches = list(key_pattern.finditer(block))
    result = {}
    for index, match in enumerate(matches):
        name = match.group(1)
        if name in result:
            raise AssertionError(f"Duplicate mapping key: {name}")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(block)
        result[name] = (match.group(2).strip(), block[match.end() : end])
    return result


def _mapping_entries(block, indent, label):
    key_pattern = re.compile(rf"^ {{{indent}}}([A-Za-z0-9_-]+):[ \t]*(.*)$")
    entries = {}
    lines = block.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        leading_spaces = len(line) - len(line.lstrip(" "))
        if leading_spaces < indent:
            raise AssertionError(
                f"{label} contains content outside its mapping: {line.strip()}"
            )
        if leading_spaces > indent:
            raise AssertionError(
                f"{label} contains a malformed nested entry: {line.strip()}"
            )
        match = key_pattern.match(line)
        if not match:
            raise AssertionError(
                f"{label} contains unsupported mapping key: {line.strip()}"
            )
        name = match.group(1)
        if name in entries:
            raise AssertionError(f"{label} contains duplicate key: {name}")
        inline_value = match.group(2).strip()
        body_lines = []
        index += 1
        while index < len(lines):
            nested = lines[index]
            if not nested.strip():
                body_lines.append(nested)
                index += 1
                continue
            nested_indent = len(nested) - len(nested.lstrip(" "))
            if nested_indent <= indent:
                break
            body_lines.append(nested)
            index += 1
        entries[name] = (inline_value, "\n".join(body_lines).strip("\n"))
    return entries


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


def _assert_execution_defaults(workflow):
    defaults = _top_level_block(workflow, "defaults")
    values = _mapping_blocks(defaults, 2)
    if set(values) != {"run"}:
        raise AssertionError("Workflow defaults must declare only run.")
    inline_value, run_body = values["run"]
    if inline_value or not run_body.strip():
        raise AssertionError("Workflow defaults.run must be a mapping.")
    run_values = _mapping_blocks(run_body, 4)
    if set(run_values) != {"shell"}:
        raise AssertionError("Workflow defaults.run must declare only shell.")
    shell_inline, shell_body = run_values["shell"]
    if shell_inline != "pwsh" or shell_body.strip():
        raise AssertionError("Workflow defaults.run.shell must be pwsh.")


def _assert_job_shape(job_body, job_name):
    job_values = _mapping_blocks(job_body, 4)
    unexpected = set(job_values) - {"runs-on", "steps", "permissions"}
    if unexpected:
        names = ", ".join(sorted(unexpected))
        raise AssertionError(f"{job_name} job contains unsupported key(s): {names}.")
    missing = {"runs-on", "steps"} - set(job_values)
    if missing:
        names = ", ".join(sorted(missing))
        raise AssertionError(f"{job_name} job is missing required key(s): {names}.")
    runs_inline, runs_body = job_values["runs-on"]
    if runs_inline != "windows-latest" or runs_body.strip():
        raise AssertionError(f"{job_name} must run on windows-latest.")
    steps_inline, steps_body = job_values["steps"]
    if steps_inline or not steps_body.strip():
        raise AssertionError(f"{job_name} must declare its steps as a YAML sequence.")
    if "permissions" not in job_values:
        return job_values
    inline_value, body = job_values["permissions"]
    if inline_value:
        raise AssertionError("Job permissions must be a YAML mapping.")
    values = _mapping_blocks(body, 6)
    if set(values) != {"contents"}:
        raise AssertionError("Job permissions must grant exactly contents: read.")
    contents_inline, contents_body = values["contents"]
    if contents_inline != "read" or contents_body.strip():
        raise AssertionError("Job permissions must grant exactly contents: read.")
    return job_values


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
    normalized = re.sub(r"\s+", " ", lowered)
    for text, description in forbidden.items():
        if text.casefold() in normalized:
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
    step_pattern = re.compile(r"(?m)^      -(?:[ \t]|$)")
    step_starts = list(step_pattern.finditer(job_body))
    if not step_starts:
        raise AssertionError("Workflow steps must be named.")
    prefix = job_body[: step_starts[0].start()]
    if any(
        line.strip() and not line.lstrip().startswith("#")
        for line in prefix.splitlines()
    ):
        raise AssertionError(
            "Workflow steps contain content outside a named step."
        )

    first_line_pattern = re.compile(r"^      - name:[ \t]*(.*?)[ \t]*$")
    result = {}
    for index, match in enumerate(step_starts):
        end = (
            step_starts[index + 1].start()
            if index + 1 < len(step_starts)
            else len(job_body)
        )
        item = job_body[match.start() : end]
        first_line, separator, body = item.partition("\n")
        name_match = first_line_pattern.fullmatch(first_line)
        if not name_match or not name_match.group(1).strip():
            raise AssertionError("Workflow steps must be named.")
        name = name_match.group(1).strip()
        if name in result:
            raise AssertionError(f"Duplicate workflow step: {name}")
        result[name] = body if separator else ""
    return result


def _assert_steps(job_values, expected_steps, job_name):
    raw_steps = _job_step_bodies(job_values["steps"][1])
    if tuple(raw_steps) != expected_steps:
        raise AssertionError(
            f"{job_name} steps must be exactly {expected_steps!r}; "
            f"got {tuple(raw_steps)!r}."
        )
    return {
        name: _mapping_entries(body, 8, f"{job_name} step {name}")
        for name, body in raw_steps.items()
    }


def _assert_step_shape(step, allowed_keys, job_name, label):
    unexpected = set(step) - set(allowed_keys)
    if unexpected:
        names = ", ".join(sorted(unexpected))
        raise AssertionError(
            f"{job_name} {label} contains unsupported step control(s): {names}."
        )


def _assert_action_reference(step, expected, job_name, label):
    if step.get("uses") != (expected, ""):
        raise AssertionError(f"{job_name} {label} must use {expected} exactly.")


def _assert_checkout_step(step, job_name):
    _assert_action_reference(step, CHECKOUT_ACTION, job_name, "Checkout Repository")
    if "with" in step:
        raise AssertionError(
            f"{job_name} Checkout Repository must not declare input overrides."
        )
    _assert_step_shape(step, {"uses"}, job_name, "Checkout Repository")


def _assert_setup_step(step, job_name):
    _assert_action_reference(step, SETUP_DOTNET_ACTION, job_name, "Setup .NET")
    with_inline, with_body = step.get("with", ("", ""))
    if with_inline or not with_body.strip():
        raise AssertionError(
            f"{job_name} Setup .NET must declare its inputs as a mapping."
        )
    inputs = _mapping_entries(with_body, 10, f"{job_name} Setup .NET inputs")
    if set(inputs) != {"dotnet-version"}:
        raise AssertionError(
            f"{job_name} Setup .NET must declare only dotnet-version."
        )
    version_inline, version_body = inputs["dotnet-version"]
    if version_body.strip() or version_inline != DOTNET_VERSION:
        raise AssertionError(f"{job_name} Setup .NET must use .NET 10.0.x.")
    _assert_step_shape(step, {"uses", "with"}, job_name, "Setup .NET")


def _assert_common_step_commands(steps, job_name):
    _assert_checkout_step(steps["Checkout Repository"], job_name)
    _assert_setup_step(steps["Setup .NET"], job_name)
    _assert_run_commands(
        steps["Resolve solution and project"],
        RESOLVE_COMMANDS,
        job_name,
        "solution and project resolution command block",
    )
    _assert_run_commands(
        steps["Restore"],
        (RESTORE_COMMAND,),
        job_name,
        "restore command",
    )


def _run_commands(step, job_name, label):
    _assert_step_shape(step, {"run"}, job_name, label)
    inline_value, body = step.get("run", ("", ""))
    if inline_value != "|":
        if not inline_value:
            raise AssertionError(f"{job_name} {label} must declare a run command.")
        if body.strip():
            raise AssertionError(
                f"{job_name} {label} contains a malformed command block."
            )
        return (inline_value,)
    commands = []
    for line in body.splitlines():
        if not line.strip():
            continue
        if not line.startswith("          "):
            raise AssertionError(
                f"{job_name} {label} contains a malformed command block."
            )
        commands.append(line[10:])
    if not commands:
        raise AssertionError(f"{job_name} {label} must declare a run command.")
    return tuple(commands)


def _assert_run_commands(step, expected, job_name, label):
    commands = _run_commands(step, job_name, label)
    if commands != expected:
        raise AssertionError(f"{job_name} must contain the exact {label}.")


def _assert_release_build_commands(steps, job_name):
    _assert_run_commands(
        steps["Build"],
        (RELEASE_BUILD_COMMAND,),
        job_name,
        "Release build command",
    )
    _assert_run_commands(
        steps["Test"],
        (RELEASE_TEST_COMMAND,),
        job_name,
        "Release test command",
    )


def _assert_formatting_commands(steps, job_name):
    _assert_run_commands(
        steps["Enforce CRLF for tracked C# files"],
        (CRLF_COMMAND,),
        job_name,
        "CRLF enforcement command",
    )
    commands = _run_commands(
        steps["Check formatting"],
        job_name,
        "whitespace and style verification",
    )
    if WHITESPACE_COMMAND not in commands:
        raise AssertionError(
            f"{job_name} must contain the exact whitespace verification command."
        )
    if STYLE_COMMAND not in commands:
        raise AssertionError(
            f"{job_name} must contain the exact style verification command."
        )
    if commands != FORMATTING_COMMANDS:
        raise AssertionError(
            f"{job_name} must contain the exact formatting command sequence."
        )


def _assert_pull_request_workflow(workflow):
    _assert_supported_top_level_keys(workflow)
    _assert_execution_defaults(workflow)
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

    job_values = {}
    for job_name in jobs:
        job_values[job_name] = _assert_job_shape(jobs[job_name][1], job_name)

    build_steps = _assert_steps(
        job_values["build-and-test"], BUILD_AND_TEST_STEPS, "build-and-test"
    )
    _assert_common_step_commands(build_steps, "build-and-test")
    _assert_release_build_commands(build_steps, "build-and-test")

    formatting_steps = _assert_steps(
        job_values["formatting"], FORMATTING_STEPS, "formatting"
    )
    _assert_common_step_commands(formatting_steps, "formatting")
    _assert_formatting_commands(formatting_steps, "formatting")


def _assert_build_workflow(workflow):
    _assert_supported_top_level_keys(workflow)
    _assert_execution_defaults(workflow)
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
    validate_job = _assert_job_shape(jobs["validate"][1], "validate")
    steps = _assert_steps(
        validate_job,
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
    _assert_common_step_commands(steps, "validate")
    _assert_release_build_commands(steps, "validate")
    _assert_formatting_commands(steps, "validate")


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
