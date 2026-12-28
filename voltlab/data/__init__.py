"""Data shared by independent readers, calculations, experiment plans and reports."""


class TraceName(str):
    # Keep the captured scan rate with the trace even after the file is replaced.
    scan = None
    technique = None
    metadata = None
    source = None
