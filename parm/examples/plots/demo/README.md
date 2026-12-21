# Plotting without operational data

This example uses two very small, invented STAT files to demonstrate how to
compare experiments. The files contain temperature partial sums for two valid
dates and three forecast hours. They are not actual NOAA verification results.
The included MET header table describes only the synthetic SL1L2 records;
do not use it as a substitute for installed MET header tables for other data.

From the repository root, in an environment with Python, PyYAML, NumPy, pandas
and Matplotlib:

```sh
python drivers/driver.py plot plan parm/examples/plots/demo/request.yaml
python drivers/driver.py plot run parm/examples/plots/demo/request.yaml
python drivers/driver.py plot status parm/examples/plots/demo/request.yaml
```

No machine profile, input forecasts, observations, HPSS access, EVS or PBS
job submission is needed. The output is written to
`parm/examples/plots/demo/output/synthetic_demo/`. Look in `plots/` for the
figure, `plot_data/` for the values used to make it, and `jobs/` for the job
record. There should be one figure with two curves and two cases per lead
for each model. The underlying RMSEs in the CSV are 2, 3, 4 K for the control
and 1, 2, 3 K for the experiment; the figure uses Fahrenheit differences.

If your checkout is read-only or shared, copy this entire demo directory to
your own writable space and point the driver to its request.yaml. Use a new
name or `--force` to deliberately repeat an already completed example.
