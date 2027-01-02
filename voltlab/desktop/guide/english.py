"""English presentation of the offline guide; never changes experiment data."""

from copy import deepcopy

from voltlab import __version__

ARTICLES = {
    "start": (
        "From design to analysis",
        [
            (
                "Choose a method",
                "Press Ctrl+K to search methods. Check the reference electrode, pH, temperature and electrode area against the experiment. Prefilled values are not measurements; leave unknown conditions blank as appropriate. The design graph shows setpoints only; the detail view shows sampling windows.",
            ),
            (
                "View data",
                "Press Ctrl+O to import BIN, TXT, CSV or supported Gamry DTA curves. If no sample is available, try the three CV examples in Experiment design. Click a file name to view one curve, or select signals of the same coordinate type to overlay them.",
            ),
            (
                "Keep a reproducible record",
                "Choose an analysis and verify its units before using Save analysis to history. VLT retains raw columns, settings and processing steps. Excel helps inspect values; SVG and PDF suit publication layout.",
            ),
            (
                "Offline design and equipment checks",
                "Offline design does not connect the device. The following applies only to documented disconnected-electrode checks, after locally confirming the equipment is idle, the port is correct and safety conditions are met. The workstation check offers local USB or an experimental computer connection. Open-circuit potential can be read once or continuously. The built-in 1 kΩ resistor supports low-amplitude checks for i-t, CV, LSV, SCV, TAFEL, CA, CC, DPV, NPV, SWV, DNPV, DPA, DDPA, TPA, ACV, SHACV, IMP, IMPE and IMPT. Keep check parameters separate from sample conditions.",
            ),
        ],
    ),
    "projects": (
        "Save projects and switch windows",
        [
            (
                "Save the workspace",
                "Press Ctrl+S to save a .vlproj copy. It retains method drafts, queued experiments, all curves, selections, figure settings and processing steps. Even at 50% playback, all imported points are saved. An existing file with the same name is preserved; choose a different name.",
            ),
            (
                "Continue an experiment",
                "Use Ctrl+Shift+O to open a project or Ctrl+N to create one. Each project uses its own window. Switch from the Project menu or with Ctrl+PageUp / Ctrl+PageDown. An asterisk in the title indicates unsaved changes.",
            ),
            (
                "Save only selected content",
                "Save plan retains the experimental sequence only. VLT saves selected curves and analysis conditions. A project is a reproducible workspace, not a replacement for separately retained instrument files. During playback or reception, mark the current time and save the project after the run ends.",
            ),
            (
                "Operations requiring manual resumption",
                "Opening a project never starts monitoring, reception, playback or an instrument connection. Batch progress and markers are available in their own history records. Model-editor parameters not yet applied need separate saving.",
            ),
        ],
    ),
    "reference": (
        "Reference electrodes, RHE and current direction",
        [
            (
                "Conversion relation",
                "E(RHE) = E(reference) + E(reference vs SHE) + ln(10) RT · pH / F. Use T in K and potential in V. Preset electrode potentials are interpolated from tables over 0–60 °C; check the electrolyte and concentration.",
            ),
            (
                "Known total offset",
                "If the total offset is measured, select Measured total offset; do not add the pH term again. For data already in RHE, select Already RHE under Potential scale of imported data. Confirm each source when reference electrodes differ or area is unknown; do not jointly fit data whose common scale cannot be confirmed.",
            ),
            (
                "Current and area",
                "Check whether positive raw current represents oxidation or reduction. Current density is total current divided by area; enter area in cm². Leaving area blank disables normalization. Verify missing information from the experiment log.",
            ),
            (
                "iR correction",
                "For signed current with oxidation positive, E(corrected) = E − I(oxidation positive) R. Use resistance in Ω and current in A. Offline correction does not alter instrument feedback.",
            ),
            (
                "Cdl and ECSA",
                "Select at least three CVs at different scan rates from the same electrode, confirm their common potential scale, and manually choose a target in the non-redox window. Target recommendation only checks the geometric overlap of forward and reverse branches; it does not identify a non-Faradaic region. Fit half the magnitude of the two-branch current difference against scan rate for total Cdl. If area is confirmed, areal capacitance is also displayed. ECSA = Cdl / Cs is reported only when an applicable Cs (μF cm⁻²) is supplied; do not assume an arbitrary specific capacitance is a known material value.",
            ),
        ],
    ),
    "peaks": (
        "Automatic peak detection and manual lines",
        [
            (
                "Peak shape",
                "The default shape follows the method. Diffusion peaks are usual for CV and LSV, Gaussian peaks for DPV and SWV, and an S-shaped wave can be selected for NPV. Confirm channel and current direction before adjusting search width.",
            ),
            (
                "Measurement convention",
                "Automatic peak detection uses unshifted potential. Peak and half-peak potentials are converted to the display scale. For diffusion peaks the current algorithm integrates area only up to the peak. Time peaks can be filtered by duration, direction and minimum current.",
            ),
            (
                "Baseline",
                "For a manual line, draw along the background. For an S-shaped wave specify the pre-wave baseline and the plateau separately. A two-point baseline interpolates the selected endpoints. The baseline changes peak height and charge.",
            ),
            (
                "Analysis during reception",
                "Peak location and baseline can change before the current segment finishes. Range overflow affects integration and fitting. Check raw points, measurement conditions and range warnings.",
            ),
        ],
    ),
    "tables": (
        "Data tables and condition comparison",
        [
            (
                "Raw data",
                "Open Data table and switch between raw data and displayed data. Enter a point number and press Enter to go to it. During playback the table contains only points available at that time.",
            ),
            (
                "Multiple records",
                "Condition comparison on the left lists selected traces, filtered results or all data by column. Click a column heading to change the reference trace. Use Differences only to compare scan rate, sensitivity and sampling interval.",
            ),
            (
                "File provenance",
                "Time and checksums are listed separately under file provenance. Unrecorded parameters remain missing. Exported Excel includes every item in the selected scope.",
            ),
            (
                "CHI file exchange",
                "Tools → Batch convert BIN creates generic TXT/CSV, not native CHI format. CHI CV TXT exchange accepts an eligible complete original CV and its matching original CHI TXT template, checking conditions, potential axis and point count. CHI660E 21.02 read back one 1,200-point synthetic CV. The same menu also offers EIS (IMP) TXT candidates only for the confirmed CHI920D 60-point Imp FT layout and matching original template; native EIS reception has not yet been verified. Neither path supports template-free writing or direct BIN writing. Retain originals; VLT remains the default native record.",
            ),
        ],
    ),
    "processing": (
        "Processing steps, baseline and point editing",
        [
            (
                "Select a curve first",
                "Open Data processing to add smoothing, background correction, baseline, cropping or point edits as needed. Steps operate in sequence and changing their order can change the result.",
            ),
            (
                "Edit a point or crop endpoints",
                "Choose a segment of a complete record and check the original point number before editing. Cropping changes which points later steps can use. Document the reason for changes to outlying experimental points.",
            ),
            (
                "Retain raw values",
                "Compare raw and displayed columns in Data table. Export Excel to inspect processing steps. Save an analysis record to recalculate later under the same settings.",
            ),
        ],
    ),
    "record": (
        "Playback, markers and recovery",
        [
            (
                "File playback",
                "Playback reads curves already open. Progress is the percentage of points read; choose playback duration below the graph, separately from the instrument's actual sampling interval.",
            ),
            (
                "Marker",
                "Save a marker at the current time to preserve point count, analysis conditions and notes. Conditions can be changed while paused. A successful marker returns the run to its previous reading or paused state.",
            ),
            (
                "Return to a marker",
                "Open a marker in History. Return to this time displays only the points then available; Apply to the entire record analyzes the full curve with those earlier settings.",
            ),
            (
                "Recovery after interruption",
                "VLT reopens committed readings. Uncommitted points can be lost on power failure, disk error or forced termination. For original CHI temporary files use Tools → Recover interrupted experiment; recovery depends on original settings, method and file integrity.",
            ),
            (
                "Stage snapshot and retention",
                "During acquisition, when enough complete points are available, VLT at the lower right saves a separate snapshot of the committed prefix without pausing acquisition. It is not a complete experiment; temporary analysis drafts are not silently archived. Automatic retention is enabled by default and can be changed in record and recovery settings; temporary crash recovery remains when disabled. A whole original record can be saved as a copy from History, and cancellation or an existing name does not overwrite it. Confirm that temporary data is no longer needed before explicitly discarding it.",
            ),
        ],
    ),
    "capture": (
        "Block reception and directory monitoring",
        [
            (
                "Square-wave voltammetry check",
                "The built-in resistor SWV check is for electrodes disconnected as specified. During capture, switch channels beside Stop; all three channels are written together. After completion, select differential, forward and reverse currents to compare. The original potential plot is in mV; raw records, intervals and peak parameters are in V.",
            ),
            (
                "Simulate reception and calculation",
                "Use Tools → Offline block reception to try SWV. Choose any display channel while all channels are saved together. A local VLRX test file can also be read as its writer appends blocks.",
            ),
            (
                "Interrupted reception",
                "Bytes that do not form a complete point are not treated as data. Offline reception saves observed points; some offline sources cannot create a curve record with fewer than two complete points. Stopping USB acquisition is not the same as stopping playback: request a normal stop and wait for exit confirmation. If exit is unconfirmed, do not start another experiment; maintain the safe connection state specified for that check and inspect the instrument locally. Overflow readings remain unchanged; check the analysis warnings.",
            ),
            (
                "Original BIN files",
                "Monitor BIN directory on the lower left imports files after saving. It cannot read a curve still held in the CHI application. VLRX is a separate local test format.",
            ),
        ],
    ),
    "plots": (
        "Figures, annotations and export",
        [
            (
                "Read points",
                "The cursor snaps to data points by default. Use the wheel to zoom, Ctrl or Shift to restrict the direction, Alt-drag to pan and double-click to reset the range.",
            ),
            (
                "Adjust the figure",
                "Choose single- or double-column layout in Figure settings and adjust coordinates, units, widths and legend. Figure annotations can be placed by coordinates or point number; point-linked annotations follow the data.",
            ),
            (
                "Export",
                "Press Ctrl+Shift+C to copy the current figure. SVG and PDF retain vectors; PNG is suited to pasting. Excel preserves data and analysis results. Batch analysis can save multi-page PDF. Verify potential scale and current units.",
            ),
            (
                "Native Origin project (OPJU)",
                "Select complete curves on the Analysis page, or export the displayed stage prefix during acquisition. The default export is OPJU. For supported figures, VoltLab can write an editable native OPJU directly offline without Origin or OrgLab installed; a verified local OrgLab 10.4 remains an alternative. Unsupported figure or worksheet structures are reported before export; no substitute format is silently written. On first opening in Origin, native graphs require project events to be allowed; do not change security settings for this. Worksheets remain readable when events are disabled. Representative Origin 2027 projects were reopened with edits preserved. For unsupported figures or axes, explicitly select PNG, SVG or PDF or retain the raw VLT.",
            ),
        ],
    ),
    "batch": (
        "Experiment sequences, macros and batch analysis",
        [
            (
                "Design a sequence",
                "Check each method's parameters before adding it to the sequence. Ctrl+Enter adds the current experiment. After importing MCR or TXT, check unmapped statements and added default conditions.",
            ),
            (
                "Continuous offline trial",
                "Choose Continuous trial next to the sequence, check each row and real-time analysis, and select display speed. The trial uses simulated signals, saves all channels per item and never connects to the workstation. After stopping, View and resume retains completed records and repeats incomplete items from their start. Open from Sequence history.",
            ),
            (
                "Match individual records",
                "Batch analyze selected data applies to a group of files. When matching plans, check the method, sample and parameter differences, particularly sampling components, area and reference electrode.",
            ),
            (
                "Results",
                "Inspect complete, pending and interrupted items by batch. Export a summary workbook or multi-page figures when needed. Macro import only creates an offline plan and never sends commands.",
            ),
        ],
    ),
    "impedance": (
        "Impedance spectra and equivalent circuits",
        [
            (
                "Coordinates",
                "Nyquist plots Re Z against −Im Z. Bode views display magnitude or phase against frequency. Confirm the sign of the original imaginary column to avoid negating it twice.",
            ),
            (
                "Circuit",
                "In Equivalent circuit specify the connections, initial values and fixed parameters. Generate a simulated spectrum to check the network. After fitting, inspect residuals, parameter bounds and the frequency range.",
            ),
            (
                "Interpretation",
                "Several models may produce similar spectra. A time or potential record at one frequency cannot replace a full frequency sweep for the same parameter identification.",
            ),
        ],
    ),
    "simulation": (
        "Numerical CV simulation and fitting",
        [
            (
                "Mechanism",
                "Choose a reaction mechanism or change components and reaction steps, and check initial concentration, electron-transfer number, rates and potential scale.",
            ),
            (
                "Compare with measurements",
                "Compare scan rate, scan direction, peak heights and peak separations before gradually freeing fit parameters. A good fit to one curve does not prove a unique mechanism.",
            ),
            (
                "Scope",
                "This uses an independent numerical solver. SIM file conditions assist comparison; point-by-point agreement with the original solver has not been demonstrated.",
            ),
        ],
    ),
    "quant": (
        "Calibration, standard addition and reporting",
        [
            (
                "Verify the signal first",
                "Enter quantitative analysis from measured results. Keep peak direction, baseline, current unit and area definition consistent, and check blanks and sample identifiers.",
            ),
            (
                "Model",
                "Distinguish external calibration, standard addition and other relations. Check dilution or volume changes, standard concentrations and fit range; do not treat an extrapolation as interpolation.",
            ),
            (
                "Retention",
                "Retain curves, processing steps and quantitative results together. Distinguish repeated readings of one sample from independently prepared samples.",
            ),
        ],
    ),
    "about": (
        "About VoltLab",
        [
            (
                "VoltLab Studio " + __version__,
                "An independent electrochemistry workbench for CHI660E files and USB checks, with simulation, real-time analysis, figures and local records.",
            ),
            (
                "Data and equipment",
                "Calculators use only their input values. Examples are marked simulated or synthetic. Open-circuit, built-in-resistor and some external WE1 simulated-load configurations have been checked. Offline playback and limited hardware checks do not establish actual electrochemical-cell, all-method, independent metrology or fail-safe acceptance. Do not start another experiment without local confirmation or if the exit state is unknown.",
            ),
            (
                "Shortcuts",
                "F1 opens contextual help. Alt+1 opens Experiment design; Alt+2 opens Data analysis; Ctrl+O imports data; Ctrl+K chooses a method; Ctrl+Shift+C copies a figure. Press Esc to close help.",
            ),
        ],
    ),
}


# The original machine method codes, link keys and manual page numbers are unchanged.
METHODS = {
    "cv": (
        "Cyclic voltammetry",
        "t(scan) = Σ |E(end) − E(start)| / v    Δt = ΔE / v",
        "Each segment follows the initial scan direction. The first starts at the initial potential; the last may end early at its specified endpoint. Two segments commonly form a full cycle. Check initial direction and segment count before comparing peak positions.",
    ),
    "lsv": (
        "Linear sweep voltammetry",
        "t(scan) = |E(end) − E(start)| / v    Δt = ΔE / v",
        "Use consistent potential units in the scan rate and potential interval. Doubling the rate halves the time for the same potential range. Use the relations below only under appropriate mass-transfer and kinetic conditions.",
    ),
    "scv": (
        "Staircase voltammetry",
        "v(avg) = ΔE / P    t(scan) = steps × period P",
        "Samples are taken at the end of each step. The sampling window must not exceed half the staircase period. The plan shortens the final step to reach the endpoint if needed. This window differs from a continuous linear scan.",
    ),
    "tafel": (
        "Tafel scan",
        "η = a + b log₁₀(|j| / j(unit))",
        "The design estimates scan time from the scan rate and includes reversal dwell for a return sweep. Fit an approximately linear window on a single reaction branch; check current sign, area, RHE conversion and iR correction. Confirm a common scale before fitting multiple curves independently, and verify each curve's measured points and coefficients. After changing the potential reference, reconfirm the fit window and equilibrium potential. Slope is reported in mV/dec.",
    ),
    "dpv": (
        "Differential pulse voltammetry",
        "P = t(base) + t(pulse)    v(avg) = ΔE / P",
        "Compare sampling windows before and near the end of a pulse. Negative amplitude reverses pulse direction. Pulse amplitude, staircase increment and sampling delay are distinct quantities.",
    ),
    "npv": (
        "Normal pulse voltammetry",
        "t(base) = P − t(pulse)",
        "Each cycle returns to the initial potential before stepping to the next pulse potential, sampling near its end. For automatic detection choose an S-shaped wave if appropriate, and ensure enough pre-wave and plateau points.",
    ),
    "dnpv": (
        "Differential normal pulse voltammetry",
        "t(base) = P − t₁ − t₂",
        "Sample both pulses near their respective ends; the x coordinate is the first-pulse potential. The sampling window is at most half the shorter pulse. The design leaves the open-circuit interval blank when selected.",
    ),
    "swv": (
        "Square-wave voltammetry",
        "P = 1 / f    t(half) = 1 / (2f)    v(avg) = ΔE f",
        "Each potential step includes forward and reverse half-cycles. When analyzing differential peaks, confirm the channel in the left panel. Individual forward and reverse currents help explain the difference.",
    ),
    "acv": (
        "AC voltammetry",
        "E(t) = E(step) + ΔE sin(2πft)",
        "The AC excitation is superimposed on each DC potential step. Each step needs at least one complete period. Distinguish fundamental response, in-phase and quadrature components, and AC peak versus peak-to-peak amplitude.",
    ),
    "shacv": (
        "Second-harmonic AC voltammetry",
        "f(response) = 2f(excitation)",
        "Apply a fundamental sinusoidal perturbation and inspect the second-harmonic response. Bias, phase and model also affect amplitude; do not directly apply a first-harmonic peak-current relation.",
    ),
    "ftacv": (
        "Fourier-transform AC voltammetry",
        "f(sample) = f × points/cycle    t(record) = total points / f(sample)",
        "Trial waveform → Harmonics and spectrum. Four points per cycle display only the fundamental; eight can reach the third harmonic, and at least sixteen can reach the sixth. Cycle amplitude, AC RMS and the CHI mean absolute deviation use different definitions. The detail plot displays the first three excitation periods.",
    ),
    "hmv": (
        "Hydrodynamic modulation voltammetry",
        "r(t) = [√r₀ + √r(mod) sin(2πft)]²",
        "There are 200 rotational-speed setpoints per cycle. The first point is one potential step from the initial potential; no partial final step is added. The trial uses two synthetic signals for a signed difference. Rotational speed is a setpoint; no external device is driven.",
    ),
    "it": (
        "Amperometric i–t",
        "N = ⌊t(record) / Δt⌋",
        "Record current versus time at constant potential. Use sampling times when integrating and verify the current direction. Use the relation below only when assumptions such as diffusion control apply.",
    ),
    "ca": (
        "Chronoamperometry",
        "N = steps × ⌊t(step) / Δt⌋",
        "Step from the initial potential to the high or low limit according to the initial direction. Each segment's relative time starts at its transition. A reverse step is affected by the concentration profile from the preceding segment.",
    ),
    "cc": (
        "Chronocoulometry",
        "Q(t) = ∫ I(t) dt    Q(total) = Q(diffusion) + Q(double layer) + Q(adsorption)",
        "Double-layer charging and adsorption can affect the intercept after a potential transition. Check charge against square-root time on a diffusion segment. Never integrate charge as if it were current.",
    ),
    "be": (
        "Controlled potential electrolysis",
        "Q = ∫ I(t) dt",
        "Distinguish pre-electrolysis and main electrolysis. Preview duration is for viewing the potential setpoint; the actual endpoint depends on criteria such as current. Check current direction, target reaction and Faradaic efficiency.",
    ),
    "dpa": (
        "Differential pulse amperometry",
        "P = t(clean) + t₁ + t₂",
        "No sampling during cleaning; sample the latter half of each pulse in the pair. Check the difference, its component currents and raw sampling times together.",
    ),
    "ddpa": (
        "Double differential pulse amperometry",
        "P = t(clean,1) + t₁ + t₂ + t(clean,2) + t₃ + t₄",
        "Each cycle includes two pulse pairs; cleaning and open-circuit intervals count toward duration. Check each group's potentials and components before interpreting the differential signal.",
    ),
    "tpa": (
        "Triple-pulse amperometry",
        "P = t₁ + t₂ + t₃",
        "Sample in the latter half of the third pulse. When its potential increments across cycles, the sequence covers both endpoints and the final step may be shorter.",
    ),
    "ipad": (
        "Integrated pulsed amperometric detection",
        "P = Σ t(stage)    Q(window) = ∫window I(t) dt",
        "Six stages form one cycle. The preview shades the integration window. Check total cycle duration and integration-window duration separately.",
    ),
    "step": (
        "Multi-potential steps",
        "N = repeats × Σ ⌊t(step) / Δt⌋",
        "Select a starting cell in the step table to paste potential and duration columns from Excel or Origin. Each step counts its complete sampling intervals independently. Restore the original table before applying if desired.",
    ),
    "ssf": (
        "Sweep and step functions",
        "t(effective) = Σ |ΔE(sweep)| / v + Σ t(step)",
        "Potential sweeps alternate with timed steps. The preview omits sweeps shorter than 10 mV and steps shorter than 1 ms or with fewer than three points. Analyze the two coordinate types separately.",
    ),
    "eis": (
        "AC impedance",
        "N = ⌈points per decade × log₁₀(f(high) / f(low))⌉ + 1",
        "Frequency uses logarithmic spacing with the last point at the lower limit. Nyquist uses −Im Z on the y-axis. In Bode view check the frequency range; also inspect fitting residuals.",
    ),
    "impt": (
        "Impedance versus time",
        "N = ⌊t(record) / Δt(record)⌋",
        "Observe impedance versus time at fixed frequency. The recording interval and AC period are distinct; a time series at one frequency cannot replace a complete spectrum.",
    ),
    "impe": (
        "Impedance versus potential",
        "N = ⌈|E(end) − E(start)| / ΔE⌉ + 1",
        "Vary DC bias at fixed frequency, counting both endpoints. The design uses point number on the x-axis. Actual elapsed time also depends on settling and per-point measurement.",
    ),
    "ocp": (
        "Open-circuit potential",
        "N = ⌊t(record) / Δt⌋",
        "Record open-circuit potential. The preview's y-axis is the scheduled sampling interval count; it does not predict the potential. After import, convert to RHE using the reference electrode, pH and temperature.",
    ),
    "ecn": (
        "Electrochemical noise",
        "f(sample) = 1 / Δt",
        "No programmed excitation is applied. Confirm whether current, potential or an auxiliary channel is recorded, and verify units, gain and sampling interval. The preview only describes scheduling.",
    ),
    "cp": (
        "Chronopotentiometry",
        "N(time priority) = Σ ⌊t(segment) / Δt⌋",
        "Record potential in constant-current stages and current in limit-hold stages. Time-priority switching may still be triggered by reaching a limit early. Fast sampling uses a common range; verify small-current output resolution.",
    ),
    "cpcr": (
        "Current ramp",
        "t(ramp) = |I(end) − I(start)| / |dI/dt|",
        "Current changes linearly at the specified slope. Point count follows the adjusted interval and includes the final valid reading. Reaching a potential limit early may shorten the run.",
    ),
    "istep": (
        "Multi-current steps",
        "N = repeats × Σ ⌊t(step) / Δt⌋",
        "Paste current and duration columns from Excel or Origin. Exceeding the point limit lengthens the recording interval; steps under 1 ms or a sampling period are skipped. Check minimum current resolution for a common range.",
    ),
    "psa": (
        "Potentiometric stripping analysis",
        "t(preview) = t(deposition) + t(quiet) + t(stripping preview)",
        "Observe current at deposition sampling times and potential at stripping sampling intervals. The preview plots the stripping current amplitude only. Actual stripping duration depends on the measured response.",
    ),
}

GROUPS = {
    "扫描与脉冲": "Sweep and pulse methods",
    "计时与电解": "Time and electrolysis",
    "阻抗与噪声": "Impedance and noise",
    "恒流与溶出": "Galvanostatic and stripping",
}

# Formula conditions and input names are presentation only. Formula expressions,
# examples, input keys, units, validation and calculations are the original RULES.
RULES = {
    "randles": (
        "Reversible diffusion peak · Randles–Ševčík",
        "Planar electrode, semi-infinite linear diffusion and reversible charge transfer. Use the magnitude of peak current. Capacitive background, adsorption and uncompensated resistance affect comparisons.",
        "Peak current magnitude",
    ),
    "surface": (
        "Reversible surface-confined peak",
        "Electroactive species are confined to the surface, transfer is reversible and site interactions are negligible. Current is proportional to scan rate.",
        "Peak current magnitude",
    ),
    "cottrell": (
        "Diffusion current · Cottrell",
        "A planar electrode is stepped sufficiently far into the mass-transfer limit. The solution is quiescent with sufficient supporting electrolyte. Neglect convection and charging current; measure t from the step.",
        "Diffusion current magnitude",
    ),
    "anson": (
        "Diffusion charge · Anson",
        "The diffusion term is the Cottrell current integrated from 0 to t. Measured charge can also include double-layer charging and reactions of adsorbed species.",
        "Diffusion charge magnitude",
    ),
    "sand": (
        "Constant-current transition time · Sand",
        "Constant total current, planar semi-infinite diffusion and uniform initial concentration. Transition time ideally estimates reactant depletion at the interface and cannot replace the measured switching time.",
        "Transition time",
    ),
    "levich": (
        "Rotating-disk limiting current · Levich",
        "Steady laminar flow, mass-transfer control and constant speed. ν is kinematic viscosity and ω = 2π × rpm / 60. In modulation experiments this only estimates the scale at the corresponding constant speed.",
        "Limiting current magnitude",
    ),
    "faraday": (
        "Faraday's law of electrolysis",
        "Assume 100% current efficiency for the target reaction. N is the amount of substance defined by its stoichiometry. Actual total charge can include side reactions and charging.",
        "Theoretical charge",
    ),
    "decay": (
        "Current decay in controlled-potential electrolysis",
        "Assume complete mixing, constant mass-transfer coefficient and volume; subtract background and use current in one direction. On a base-10 logarithmic scale the result is −kAt / (V ln 10).",
        "Remaining current fraction",
    ),
    "tafel": (
        "Single-branch Tafel slope",
        "Valid only when one branch of a single charge-transfer step dominates and mass-transfer effects are negligible. α is the branch's effective transfer coefficient. Fit measured slope over the selected window.",
        "Theoretical slope magnitude",
    ),
    "rct": (
        "Charge-transfer resistance",
        "Small-signal charge-transfer model near equilibrium. I₀ is total exchange current; if a current density is entered, resistance has different dimensions.",
        "Charge-transfer resistance",
    ),
    "corner": (
        "Characteristic frequency of ideal parallel RC",
        "For one ideal parallel RC, take the maximum of −Im Z. A purely resistive series element shifts only the real axis. Multiple time constants or constant-phase elements require separate fitting.",
        "Characteristic frequency",
    ),
    "normal": (
        "Normal pulse limiting current",
        "Ideal diffusion control with concentration fully recovered before the pulse. Delay t runs from the rising edge to sampling; use the instantaneous limiting value.",
        "Limiting current magnitude",
    ),
    "pulse": (
        "Differential pulse peak current",
        "Approximate magnitude for reversible planar diffusion. Measure t from the rising edge; |ΔE| is one potential jump. Finite windows, background and residual effects between pulses change observed peak height.",
        "Differential peak current magnitude",
    ),
    "ac": (
        "Small-amplitude AC peak current",
        "First-harmonic Faradaic current for reversible planar diffusion. ω = 2πf; ΔE is the sine peak amplitude and must be much smaller than RT/(nF). Excludes double-layer current.",
        "First-harmonic peak magnitude",
    ),
    "half_wave": (
        "Reversible half-wave and AC peak potential",
        "Reversible diffusion with a common reference electrode.",
        "Potential",
    ),
    "wave": (
        "Steady reversible wave potential",
        "Use same-direction magnitudes with 0 < I < Iʟ.",
        "Potential",
    ),
    "drop_end": (
        "Instantaneous Ilkovič current",
        "Dropping mercury electrode only. Measure t from drop formation through detachment. Use the displayed lab units.",
        "Instantaneous magnitude",
    ),
    "drop_mean": (
        "Mean Ilkovič current",
        "Dropping mercury electrode only. Average over one complete drop lifetime in the displayed units.",
        "Mean magnitude",
    ),
    "dp_peak": (
        "Differential pulse peak potential",
        "Reversible system plotted against the pre-pulse potential. Use final minus initial potential.",
        "Peak potential",
    ),
    "dp_width": (
        "Small-pulse peak width",
        "Reversible system with nonzero amplitude below 10 mV.",
        "Full width at half maximum",
    ),
    "square": (
        "Square-wave differential peak current",
        "Reversible approximation. Time from the pulse edge. Use the potential jump, not the staircase increment.",
        "Differential peak magnitude",
    ),
    "reverse": (
        "Reverse diffusion current",
        "Large double step with positive forward current. Time from the first step must exceed τ.",
        "Reverse current",
    ),
    "reverse_ratio": (
        "Reverse to forward current ratio",
        "Reversible planar diffusion. Both times start at the first step, 0 < t𝒻 ≤ τ < t.",
        "Current ratio",
    ),
    "charging": (
        "Step charging current",
        "Series RC with total capacitance and uncompensated resistance. Use final minus initial potential.",
        "Charging current",
    ),
    "total_charge": (
        "Forward step charge",
        "Large step with positive diffusion and adsorption terms. Use signed charging contribution and zero coverage if absent.",
        "Total charge",
    ),
    "quarter": (
        "Quarter-wave potential",
        "Reversible constant-current segment with transition time τ.",
        "Quarter-wave potential",
    ),
    "chrono": (
        "Reversible chronopotential",
        "Constant current only, 0 < t < τ. The quarter-wave potential uses E° and both diffusivities.",
        "Potential",
    ),
    "chrono_irrev": (
        "Irreversible chronopotential",
        "Totally irreversible reduction at constant current, 0 < t < τ.",
        "Potential",
    ),
    "overpotential": (
        "Tafel overpotential",
        "Dominant cathodic branch with negligible mass transfer effects. Use magnitudes.",
        "Overpotential",
    ),
    "koutecky": (
        "Koutecký–Levich current",
        "Constant rotation with same-direction kinetic and limiting currents. Estimate Iʟ with the Levich equation.",
        "Current magnitude",
    ),
    "mod_amp": (
        "Hydrodynamic current amplitude",
        "Quasi-steady laminar flow. Δω = 2πΔr/60 for square-root modulation.",
        "Modulation amplitude",
    ),
    "mod_current": (
        "Hydrodynamic instantaneous current",
        "Quasi-steady Levich response without hydrodynamic lag. Enter center speed parameter r₀ and modulation frequency.",
        "Instantaneous current",
    ),
    "scan_charge": (
        "Scan charging current",
        "Constant scan rate and total double-layer capacitance.",
        "Charging magnitude",
    ),
    "cv_width": (
        "Reversible peak to half-peak separation",
        "Planar diffusion. Compare the peak and half-height potential on one branch.",
        "Separation",
    ),
    "surface_width": (
        "Reversible surface peak width",
        "Ideal reversible adsorption without site interactions.",
        "Full width at half maximum",
    ),
    "irrev_width": (
        "Irreversible surface peak width",
        "Totally irreversible surface reaction. Use the rate-limiting electron count.",
        "Full width at half maximum",
    ),
    "thin": (
        "Reversible thin-layer peak current",
        "Ideal thin layer. Enter the active layer volume.",
        "Peak magnitude",
    ),
    "thin_irrev": (
        "Irreversible thin-layer peak current",
        "Uniform active volume V. The constant e is Euler’s number.",
        "Peak magnitude",
    ),
    "surface_irrev": (
        "Irreversible surface peak current",
        "Surface-confined reaction. The constant e is Euler’s number.",
        "Peak magnitude",
    ),
    "phase": (
        "Half-wave phase cotangent",
        "Small signal at the half-wave potential. Returns the cotangent of phase shift.",
        "Phase cotangent",
    ),
    "warburg": (
        "Semi-infinite Warburg coefficient",
        "Planar semi-infinite diffusion with separate bulk concentrations and diffusivities.",
        "Warburg coefficient",
    ),
    "zw": (
        "Warburg impedance component",
        "Semi-infinite diffusion. The negative imaginary part is plotted upward.",
        "Real and negative imaginary component",
    ),
    "faradaic": (
        "Faradaic impedance magnitude",
        "Charge transfer in series with diffusion. Enter zero Rct for the reversible limit.",
        "Magnitude",
    ),
    "cell_real": (
        "Cell impedance real part",
        "ω = 2πf, Zꜰ = Rct + (1−j)σ/√ω. Total capacitance in parallel with the Faradaic branch.",
        "Real part Re Z",
    ),
    "cell_imag": (
        "Cell impedance negative imaginary part",
        "ω = 2πf, Zꜰ = Rct + (1−j)σ/√ω. Series resistance has no effect on this coordinate.",
        "Negative imaginary part −Im Z",
    ),
    "cv_irrev": (
        "Irreversible diffusion peak current",
        "At 25 °C only. Inputs are converted to A, cm², mol/cm³, cm²/s and V/s for this coefficient.",
        "Peak magnitude",
    ),
    "cv_irrev_peak": (
        "Irreversible diffusion peak potential",
        "Planar diffusion on the irreversible reduction branch. Use scan rate magnitude.",
        "Peak potential",
    ),
    "thin_peak": (
        "Irreversible thin-layer peak potential",
        "Irreversible reduction with active layer volume V.",
        "Peak potential",
    ),
    "linear": (
        "Small-overpotential current",
        "ΔE = E − E°. Only for ∣nFΔE∣ ≪ RT and negligible mass transfer effects.",
        "Current",
    ),
    "log_decay": (
        "Logarithmic electrolysis current ratio",
        "Well mixed with same-direction current. Converted directly from the exponential law.",
        "Base-ten log ratio",
    ),
    "drop_cap": (
        "Instantaneous mercury drop charging current",
        "Dropping mercury electrode only. Use integral areal capacitance, time from drop formation and displayed units.",
        "Charging current",
    ),
    "drop_cap_mean": (
        "Mean mercury drop charging current",
        "Dropping mercury electrode only. Average over a full drop lifetime in the displayed units.",
        "Mean current",
    ),
    "cv_half": (
        "Reversible diffusion half-peak potential",
        "Half-height potential on the reversible reduction branch with planar diffusion.",
        "Half-peak potential",
    ),
    "ads_peak": (
        "Reversible adsorption peak potential",
        "Enter the ratio of adsorption coefficients in matching units.",
        "Peak potential",
    ),
    "ads_irrev_peak": (
        "Irreversible surface peak potential",
        "Surface-confined reduction with a first-order surface rate constant.",
        "Peak potential",
    ),
    "preceding": (
        "Preceding reaction scan-rate slope",
        "Reversible preceding reaction and reversible electron transfer. Slope per natural logarithm of scan rate.",
        "Natural-log slope",
    ),
    "following": (
        "Following reaction peak potential",
        "Reversible electron transfer followed by an irreversible first-order chemical reaction.",
        "Peak potential",
    ),
    "catalytic": (
        "Catalytic limiting current",
        "Second-order catalysis with excess co-reactant and pseudo-first-order rate kCz.",
        "Limiting magnitude",
    ),
    "strip": (
        "Thin-film stripping peak current",
        "Thin layer or mercury film. Use the metal concentration in the film and active film volume Aℓ.",
        "Peak magnitude",
    ),
    "mod_speed": (
        "Instantaneous modulated rotation speed",
        "Enter center parameter r₀ and modulation frequency f. Nominal setpoint only.",
        "Rotation speed",
    ),
    "tafel_net": (
        "Net charge-transfer current",
        "Single step without mass transfer limitations. η = E − E°, positive reduction current.",
        "Net current",
    ),
    "reverse_charge": (
        "Reverse diffusion charge recovered",
        "Integral of the reverse diffusion current magnitude, excluding charging and adsorption. Time starts at the first step, t ≥ τ. The printed total-charge signs are inconsistent.",
        "Recovered charge magnitude",
    ),
    "preceding_half": (
        "Preceding reaction half-peak potential",
        "Approximation for a reversible preceding reaction at 25 °C. Use numerical values of v in V/s and the first-order backward rate in inverse seconds.",
        "Half-peak potential",
    ),
    "mercury_strip": (
        "Hanging mercury drop stripping peak",
        "Hanging mercury drop approximation at 25 °C using metal concentration and diffusivity in mercury. Converted to cm, mol, V and s. Requires a positive peak.",
        "Stripping peak current",
    ),
}

FIELDS = {
    "n": "Electron-transfer number n",
    "area": "Effective area A",
    "conc": "Bulk concentration c",
    "diff": "Diffusion coefficient D",
    "temp": "Temperature T",
    "rate": "Scan rate v",
    "surface": "Surface coverage Γ",
    "time": "Elapsed time t",
    "current": "Current magnitude |I|",
    "exchange": "Exchange current I₀",
    "viscosity": "Kinematic viscosity ν",
    "rpm": "Rotation speed",
    "amount": "Amount of substance N",
    "bulk": "Solution volume V",
    "transfer": "Mass-transfer coefficient k",
    "alpha": "Transfer coefficient α",
    "freq": "Frequency f",
    "amplitude": "AC peak amplitude ΔE",
    "resistance": "Resistance R",
    "capacitance": "Capacitance C",
    "width": "Sampling delay t",
    "pulse": "Pulse amplitude |ΔE|",
    "formal": "Standard potential E°",
    "red": "Reduced species diffusivity Dᵣ",
    "oxid": "Oxidized species diffusivity Dₒ",
    "jump": "Signed potential change ΔE",
    "limit": "Limiting current magnitude Iʟ",
    "half": "Half-wave potential E½",
    "transition": "Transition time τ",
    "forward": "Forward step duration τ",
    "sample": "Forward sample time t𝒻",
    "charge": "Double-layer charge Qdl",
    "coverage": "Initial coverage Γₒ",
    "elapsed": "Time since step t",
    "kinetic": "Kinetic current magnitude Iₖ",
    "modulation": "Rotation modulation Δr",
    "phase_time": "Modulation time t",
    "flow": "Mercury flow rate m",
    "drop": "Drop lifetime tₘₐₓ",
    "speed": "Standard rate constant k°",
    "na": "Rate-limiting step electrons nₐ",
    "red_conc": "Reduced concentration cᵣ",
    "ox_conc": "Oxidized concentration cₒ",
    "sigma": "Warburg coefficient σ",
    "ct": "Charge-transfer resistance Rct",
    "ru": "Uncompensated resistance Ru",
    "cd": "Total double-layer capacitance Cd",
    "small": "Pulse magnitude ∣ΔE∣",
    "eta": "Potential difference ΔE",
    "integral": "Integral areal capacitance Cᵢ",
    "pzc": "Potential of zero charge Ez",
    "bias": "Electrode potential E",
    "adsorption": "Adsorption coefficient ratio bₒ/bᵣ",
    "surface_k": "Surface rate constant k°",
    "reaction": "Following reaction rate constant k",
    "second": "Second-order rate constant k",
    "reagent": "Co-reactant concentration Cz",
    "thickness": "Film thickness ℓ",
    "metal": "Metal concentration in film c",
    "backward": "Backward rate constant kᵦ",
    "mercury": "Diffusivity in mercury Dₘ",
    "radius": "Drop radius r₀",
}


def translate(topic):
    """Return an independent presentation copy of a topic, with stable machine fields."""
    page = deepcopy(topic)
    key = page["id"]
    if key.startswith("method-"):
        title, relation, note = METHODS[key.removeprefix("method-")]
        page.update(title=page["code"] + " · " + title, relation=relation, note=note)
        page["displayGroup"] = GROUPS[page["group"]]
    elif key.startswith("calc-"):
        title, condition, result = RULES[key.removeprefix("calc-")]
        page["title"] = title
        rule = page["calculator"]
        rule.update(name=title, condition=condition, result=result)
        for field in rule["fields"]:
            field["label"] = FIELDS[field["key"]]
    else:
        title, articles = ARTICLES[key]
        page.update(title=title, articles=deepcopy(articles))
    return page
