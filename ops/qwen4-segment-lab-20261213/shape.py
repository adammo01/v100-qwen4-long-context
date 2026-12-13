import bench

for policy in ("special", "control"):
    bench.options.policy = policy
    for layout in ("single", "tools"):
        bench.run(75, layout)
