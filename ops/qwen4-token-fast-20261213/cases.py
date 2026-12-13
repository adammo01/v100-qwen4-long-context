"""Synthetic conversations with no user content."""


def history(n, mode="code"):
    msgs = [dict(role="system", content="Review code. 保留完整内容。")]
    for i in range(n):
        name = f"file_{i}.py"
        data = "".join(
            f"def test_{i}_{j}(cache):\n    return cache.get({j}, {i})\n"
            for j in range(61 if mode != "short" else 1)
        )
        if mode == "tool":
            if i == 0:
                msgs.append(dict(role="user", content="Please review the files."))
            msgs.extend(
                [
                    dict(
                        role="assistant",
                        content="",
                        reasoning_content=f"Read {name}.",
                        tool_calls=[
                            dict(
                                type="function",
                                id=str(i),
                                function=dict(
                                    name="read", arguments='{"file":"' + name + '"}'
                                ),
                            )
                        ],
                    ),
                    dict(role="tool", tool_call_id=str(i), content=data),
                ]
            )
        else:
            msgs.append(dict(role="user", content=name + "\n" + data))
        msgs.append(
            dict(
                role="assistant",
                content=f"Checked {name}.",
                reasoning_content=f"Review {i}.",
            )
        )
    return msgs + [dict(role="user", content="请总结未通过的测试。")]


def single():
    return [dict(role="user", content="".join(m["content"] for m in history(75)))]
