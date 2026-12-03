import ast
import json
import re

import streamlit as st


def message_content(content):
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            return content
        if isinstance(parsed, dict) and isinstance(parsed.get("response"), str):
            return parsed["response"]
    return content


def decode_line_breaks(text: str) -> str:
    result = []
    quote = None
    in_comment = False
    index = 0
    while index < len(text):
        if quote:
            if text.startswith(quote, index):
                result.append(quote)
                index += len(quote)
                quote = None
            elif text[index] == "\\" and index + 1 < len(text):
                result.append(text[index : index + 2])
                index += 2
            else:
                result.append(text[index])
                index += 1
        elif text.startswith("\\n", index):
            result.append("\n")
            index += 2
            in_comment = False
        elif not in_comment and text[index] in ("'", '"'):
            char = text[index]
            quote = char * 3 if text.startswith(char * 3, index) else char
            result.append(quote)
            index += len(quote)
        else:
            if text[index] == "#":
                in_comment = True
            elif text[index] == "\n":
                in_comment = False
            result.append(text[index])
            index += 1
    return "".join(result)


def code_content(text: str) -> str:
    if "\\n" in text:
        if "\n" not in text:
            for opening in ('"""python\\n', '"""\\n'):
                if text.startswith(opening) and text.endswith('\\n"""'):
                    text = text[len(opening) : -len('\\n"""')]
                    break
        try:
            ast.parse(text)
        except SyntaxError:
            try:
                decoded = json.loads(f'"{text}"')
            except json.JSONDecodeError:
                text = decode_line_breaks(text)
            else:
                try:
                    ast.parse(decoded)
                except SyntaxError:
                    line_breaks_decoded = decode_line_breaks(text)
                    try:
                        ast.parse(line_breaks_decoded)
                    except SyntaxError:
                        text = decoded
                    else:
                        text = line_breaks_decoded
                else:
                    text = decoded
    lines = text.strip().splitlines()
    if len(lines) >= 2 and (
        (lines[0].strip() in ('"""python', '"""') and lines[-1].strip() == '"""')
        or (lines[0].strip() in ("```python", "```") and lines[-1].strip() == "```")
    ):
        return "\n".join(lines[1:-1])
    return text


def markdown_content(text: str) -> str:
    parts = re.split(r"(```.*?```|`[^`]*`)", text, flags=re.DOTALL)
    if not any(
        "\\n" in part
        and (
            not part.startswith("`")
            or part.startswith("`python\\n")
            or re.match(r"```[^\n\\]*\\n", part)
        )
        for part in parts
    ):
        return text

    decoded_json = False
    if "\n" not in text and ('\\"' in text or "\\\\" in text):
        try:
            text = json.loads(f'"{text}"')
            decoded_json = True
        except json.JSONDecodeError:
            pass

    parts = re.split(r"(```.*?```|`[^`]*`)", text, flags=re.DOTALL)
    for index, part in enumerate(parts):
        if part.startswith(("`python\\n", "`python\n")) and part.endswith("`"):
            code = part[1:-1]
            parts[index] = f"```{code if decoded_json else decode_line_breaks(code)}```"
        elif not decoded_json and part.startswith("```"):
            parts[index] = decode_line_breaks(part)
        elif not decoded_json and not part.startswith("`"):
            parts[index] = part.replace("\\n", "\n")
    return "".join(parts)


def display_analysis(analysis: dict):
    if (
        not isinstance(analysis.get("is_optimal"), bool)
        or not isinstance(analysis.get("issues"), str)
        or not isinstance(analysis.get("improvements"), str)
    ):
        st.error("The analysis response has an unexpected format.")
        return
    if analysis["is_optimal"]:
        st.success("The code was assessed as optimal.")
    else:
        st.warning("Improvements are suggested for the code.")
    st.subheader("Identified issues")
    st.write(analysis["issues"])
    st.subheader("Suggested improvements")
    st.write(analysis["improvements"])


def display_result(endpoint: str, result: dict):
    if endpoint == "/analyze":
        display_analysis(result)
    elif endpoint == "/generate_test":
        if isinstance(result.get("test"), str):
            st.subheader("Generated test")
            st.code(code_content(result["test"]), language="python")
        else:
            st.error("The test response has an unexpected format.")
    elif endpoint == "/explain_test":
        if isinstance(result.get("explanation"), str):
            st.subheader("Test explanation")
            st.markdown(markdown_content(result["explanation"]))
        else:
            st.error("The explanation response has an unexpected format.")
    else:
        analysis = result.get("analysis", result)
        if not isinstance(analysis, dict):
            st.error("The pipeline response has an unexpected format.")
            return
        display_analysis(analysis)
        if isinstance(result.get("test"), str):
            st.subheader("Generated test")
            st.code(code_content(result["test"]), language="python")
        if isinstance(result.get("explanation"), str):
            st.subheader("Test explanation")
            st.markdown(markdown_content(result["explanation"]))
