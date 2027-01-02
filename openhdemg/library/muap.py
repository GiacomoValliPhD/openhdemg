"""
This module contains functions to produce and analyse MU action potentials
(MUAPs).
"""

import gc
import copy
import time
import warnings
from functools import reduce

import numpy as np
import pandas as pd
from scipy import signal
from joblib import Parallel, delayed
from joblib.externals.loky import get_reusable_executor

import matplotlib.pyplot as plt
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QIcon, QTextCursor, QTextCharFormat, QColor
from PySide6.QtWidgets import (
    QMainWindow, QVBoxLayout, QHBoxLayout, QWidget, QLabel, QComboBox,
    QPushButton, QPlainTextEdit, QDockWidget, QSizePolicy, QMessageBox,
)

from openhdemg.library.plotemg import (
    plot_idr, plot_muaps, plot_muaps_for_cv,
)
from openhdemg.library.tools import delete_mus
from openhdemg.library.electrodes import sort_rawemg
from openhdemg.library.mathtools import (
    norm_twod_xcorr, norm_xcorr, find_mle_teta, mle_cv_est,
)

from openhdemg.ui.qt_matplotlib import (
    check_app, close_and_delete_widget, release_canvas_figure,
    run_window_blocking, set_canvas_figure,
)


def diff(sorted_rawemg):
    """
    Calculate single differential (SD) of RAW_SIGNAL on matrix rows.

    Parameters
    ----------
    sorted_rawemg : dict
        A dict containing the sorted electrodes.
        Every key of the dictionary represents a different column of the
        matrix. Rows are stored in the dict as a pd.DataFrame.
        Electrodes can be sorted with the function emg.sort_rawemg.

    Returns
    -------
    sd : dict
        A dict containing the single differential signal.
        Every key of the dictionary represents a different column of the
        matrix.
        Rows are stored in the dict as a pd.DataFrame.

    See also
    --------
    - double_diff : calculate double differential of RAW_SIGNAL on matrix rows.

    Notes
    -----
    The returned sd will contain one less matrix row.

    Examples
    --------
    Calculate single differential of a DEMUSE file with the channels already
    sorted.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="DEMUSE")
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile,
    ...     code="None",
    ...     orientation=180,
    ...     dividebycolumn=True,
    ...     n_rows=13,
    ...     n_cols=5,
    ... )
    >>> sd = emg.diff(sorted_rawemg)
    >>> sd["col0"]
                 1         2         3  ...        10        11  12
    0     -0.003052  0.005086 -0.009155 ...  0.001526  0.016785 NaN
    1     -0.008647  0.008138 -0.010173 ... -0.001017 -0.015259 NaN
    2     -0.005595  0.005595 -0.013733 ...  0.003560  0.007629 NaN
    3     -0.010681  0.007121 -0.009664 ... -0.001526 -0.015259 NaN
    4     -0.005595  0.005086 -0.011190 ...  0.001017  0.017293 NaN
    ...         ...       ...       ... ...       ...       ...  ..
    63483 -0.000509  0.007121 -0.007629 ... -0.006612  0.022380 NaN
    63484 -0.005086  0.005595 -0.004578 ... -0.005595 -0.045776 NaN
    63485 -0.004069  0.001017 -0.003560 ... -0.005086 -0.005086 NaN
    63486 -0.002035  0.006104 -0.010681 ... -0.007121  0.020345 NaN
    63487 -0.008647  0.000000 -0.010681 ... -0.011190 -0.027466 NaN

    Calculate single differential of an OTB file where the channels need to be
    sorted.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ... )
    >>> sd = emg.diff(sorted_rawemg)
    """

    # Create a dict of pd.DataFrames for the single differential
    # {"col0": {}, "col1": {}, "col2": {}, "col3": {}, "col4": {}}
    sd = {col: {} for col in sorted_rawemg.keys()}

    # Loop matrix columns
    for col in sorted_rawemg.keys():
        # Loop matrix rows
        for pos, row in enumerate(sorted_rawemg[col].columns):
            if pos > 0:
                res = (
                    sorted_rawemg[col].loc[:, row - 1] - sorted_rawemg[col].loc[:, row]
                )
                sd[col][row] = res

        sd[col] = pd.DataFrame(sd[col])

    return sd


def double_diff(sorted_rawemg):
    """
    Calculate double differential (DD) of RAW_SIGNAL on matrix rows.

    Parameters
    ----------
    sorted_rawemg : dict
        A dict containing the sorted electrodes.
        Every key of the dictionary represents a different column of the
        matrix. Rows are stored in the dict as a pd.DataFrame.
        Electrodes can be sorted with the function emg.sort_rawemg.

    Returns
    -------
    dd : dict
        A dict containing the double differential signal.
        Every key of the dictionary represents a different column of the
        matrix. Rows are stored in the dict as a pd.DataFrame.

    See also
    --------
    - diff : Calculate single differential of RAW_SIGNAL on matrix rows.

    Notes
    -----
    The returned dd will contain two less matrix rows.

    Examples
    --------
    Calculate double differential of a DEMUSE file with the channels already
    sorted.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="DEMUSE")
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile,
    ...     code="None",
    ...     orientation=180,
    ...     dividebycolumn=True,
    ...     n_rows=13,
    ...     n_cols=5,
    ... )
    >>> dd = emg.double_diff(sorted_rawemg)
    >>> dd["col0"]
                 2         3         4  ...            10        11  12
    0      0.008138 -0.014242  0.012716 ...  4.577637e-03  0.015259 NaN
    1      0.016785 -0.018311  0.022380 ...  8.138018e-03 -0.014242 NaN
    2      0.011190 -0.019328  0.021362 ...  1.780192e-02  0.004069 NaN
    3      0.017802 -0.016785  0.014750 ...  1.118978e-02 -0.013733 NaN
    4      0.010681 -0.016276  0.017802 ...  4.577637e-03  0.016276 NaN
    ...         ...       ...       ... ...           ...       ...  ..
    63483  0.007629 -0.014750  0.011698 ... -4.656613e-10  0.028992 NaN
    63484  0.010681 -0.010173  0.011698 ... -2.543131e-03 -0.040181 NaN
    63485  0.005086 -0.004578  0.004069 ... -6.612142e-03  0.000000 NaN
    63486  0.008138 -0.016785  0.013733 ... -1.068115e-02  0.027466 NaN
    63487  0.008647 -0.010681  0.019836 ... -1.068115e-02 -0.016276 NaN

    Calculate double differential of an OTB file where the channels need to be
    sorted.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile=emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ...     dividebycolumn=True,
    ... )
    >>> dd = emg.double_diff(sorted_rawemg)
    """

    # Create a dict of pd.DataFrames for the double differential
    # {"col0": {}, "col1": {}, "col2": {}, "col3": {}, "col4": {}}
    dd = {col: {} for col in sorted_rawemg.keys()}

    # Loop matrix columns
    for col in sorted_rawemg.keys():
        # Loop matrix rows
        for pos, row in enumerate(sorted_rawemg[col].columns):
            if pos > 1:
                res = (
                    -sorted_rawemg[col].loc[:, row - 2]
                    + 2 * sorted_rawemg[col].loc[:, row - 1]
                    - sorted_rawemg[col].loc[:, row]
                )
                dd[col][row] = res

        dd[col] = pd.DataFrame(dd[col])

    return dd


def extract_delsys_muaps(emgfile):
    """
    Extract MUAPs obtained from Delsys decomposition.

    The extracted MUAPs will be stored in the same structure of the MUAPs
    obtained with the ``sta`` function.

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile.

    Returns
    -------
    muaps_dict : dict
        dict containing a dict of MUAPs (pd.DataFrame) for every MUs.

    See also
    --------
    - sta : Computes the spike-triggered average (STA) of every MUs.

    Notes
    -----
    The returned file can be used wherever MUAPs from spike triggered
    averaging are required.

    Examples
    --------
    Visualise the MUAPs of the first MU.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="DELSYS")
    >>> muaps = emg.extract_delsys_muaps(emgfile)
    >>> emg.plot_muaps(muaps[0])

    Visualise the MUAPs of the first 3 MUs.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="DELSYS")
    >>> muaps = emg.extract_delsys_muaps(emgfile)
    >>> emg.plot_muaps([muaps[0], muaps[1], muaps[2]])
    """

    all_muaps = emgfile["EXTRAS"]
    muaps_dict = {mu: None for mu in range(emgfile["NUMBER_OF_MUS"])}
    for mu in range(emgfile["NUMBER_OF_MUS"]):
        df = pd.DataFrame(all_muaps.filter(regex=f"MU_{mu}_CH_"))
        df.columns = range(len(df.columns))
        muaps_dict[mu] = {"col0": df}

    return muaps_dict


def sta(
    emgfile, sorted_rawemg, firings=[0, 50], timewindow=50
):
    """
    Computes the spike-triggered average (STA) of every MUs.

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile.
    sorted_rawemg : dict
        A dict containing the sorted electrodes.
        Every key of the dictionary represents a different column of the
        matrix. Rows are stored in the dict as a pd.DataFrame.
    firings : list or str {"all"}, default [0, 50]
        The range of firings to be used for the STA.
        If a MU has less firings than the range, the upper limit
        is adjusted accordingly.

        ``all``
            The STA is calculated over all the firings.
    timewindow : int, default 50
        Timewindow to compute STA in milliseconds.

    Returns
    -------
    sta_dict : dict
        dict containing a dict of STA (pd.DataFrame) for every MUs.

    See also
    --------
    - unpack_sta : build a common pd.DataFrame from the sta dict containing
        all the channels.
    - pack_sta : pack the pd.DataFrame containing STA to a dict.
    - st_muap : generate spike triggered MUs action potentials
        over the entire spike train of every MUs.

    Notes
    -----
    The returned file is called ``sta_dict`` for convention.

    Examples
    --------
    Calculate STA of all the MUs in the emgfile on the first 25 firings
    and in a 50 ms time-window.
    Access the STA of the column 0 of the first MU (number 0).

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile=emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ... )
    >>> sta = emg.sta(
    ...     emgfile=emgfile,
    ...     sorted_rawemg=sorted_rawemg,
    ...     firings=[0,25],
    ...     timewindow=50,
    ... )
    >>> sta[0]["col0"]
         0          1          2  ...        10         11         12
    0   NaN  -7.527668  -7.141111 ... -1.464846 -21.606445 -14.180500
    1   NaN -16.662600 -14.038087 ...  2.868650 -19.246420 -15.218098
    2   NaN -21.443687 -15.116375 ...  5.615236 -16.052244 -13.854978
    3   NaN -17.822264  -9.989420 ...  6.876628 -12.451175 -12.268069
    4   NaN -14.567060  -8.748373 ... -1.403812 -14.241538 -16.703283
    ..   ..        ...        ... ...       ...        ...        ...
    97  NaN  19.388836  25.166826 ... 39.591473  23.681641  19.653318
    98  NaN   8.870444  16.337074 ... 28.706865  20.548504   8.422853
    99  NaN  -1.037601   7.446290 ... 18.086752  16.276041   0.040688
    100 NaN  -2.766926   5.371094 ... 11.006674  14.261881  -0.712078
    101 NaN   3.214517   9.562176 ...  4.475910  10.742184  -0.284828

    Calculate STA of the differential signal on all the firings.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile=emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ... )
    >>> sd = emg.diff(sorted_rawemg=sorted_rawemg)
    >>> sta = emg.sta(
    ...     emgfile=emgfile,
    ...     sorted_rawemg=sd,
    ...     firings="all",
    ...     timewindow=50,
    ... )
    >>> sta[0]["col0"]
         1         2          3  ...         10         11         12
    0   NaN -0.769545  11.807394 ...   3.388641  14.423187   1.420190
    1   NaN -1.496154  11.146843 ...   4.637086  12.312718   3.408456
    2   NaN -3.263135   9.660598 ...   6.258748   9.478946   5.974706
    3   NaN -4.125159   9.257659 ...   6.532877   5.558562   7.708665
    4   NaN -4.234151   9.379863 ...   6.034157   1.506064   8.722610
    ..   ..       ...        ... ...        ...        ...        ...
    97  NaN -6.126635   1.225329 ... -10.050324   1.522576  -9.568117
    98  NaN -6.565903   0.571378 ...  -8.669765   4.643692 -10.714180
    99  NaN -6.153056  -0.105689 ...  -6.836730   7.272696 -12.623180
    100 NaN -5.452869  -0.587892 ...  -7.411412   8.504627 -14.727043
    101 NaN -4.587545  -0.855417 ... -10.549041   9.802613 -15.820260
    """

    # Compute half of the timewindow in samples
    timewindow_samples = round((timewindow / 1000) * emgfile["FSAMP"])
    halftime = round(timewindow_samples / 2)
    tottime = halftime * 2

    # Container of the STA for every MUs
    # {0: {}, 1: {}, 2: {}, 3: {}}
    sta_dict = {mu: {} for mu in range(emgfile["NUMBER_OF_MUS"])}

    # Calculate STA on sorted_rawemg for every mu and put it into sta_dict[mu]
    for mu in sta_dict.keys():
        # Check if there are firings in this MU
        tot_firings = len(emgfile["MUPULSES"][mu])
        if tot_firings == 0:
            warnings.warn(f"Empty MU {mu} in sta(). It will be set to 0.")

        # Set firings if firings="all"
        if firings == "all":
            firings_ = [0, tot_firings]
        else:
            firings_ = firings

        # Get current mupulses
        thismups = emgfile["MUPULSES"][mu][firings_[0]: firings_[1]]

        # Calculate STA for each column in sorted_rawemg
        sorted_rawemg_sta = {}
        for col in sorted_rawemg.keys():
            row_dict = {}
            for row in sorted_rawemg[col].columns:
                emg_array = sorted_rawemg[col][row].to_numpy()
                # Calculate STA using NumPy vectorized operations
                sta_values = []
                if len(thismups) > 0:  # Manage exception of no firings
                    for pulse in thismups:
                        ls = emg_array[pulse - halftime: pulse + halftime]
                        # Avoid incomplete muaps
                        if len(ls) == tottime:
                            sta_values.append(ls)
                # Handle both an empty MU and a selection with no complete
                # windows, while preserving the empty channel.
                if len(sta_values) == 0:
                    if np.all(np.isnan(emg_array)):
                        sta_values.append(np.full((tottime, ), np.nan))
                    else:
                        sta_values.append(np.full((tottime, ), 0))
                row_dict[row] = np.mean(sta_values, axis=0)
            sorted_rawemg_sta[col] = pd.DataFrame(row_dict)
        sta_dict[mu] = sorted_rawemg_sta

    return sta_dict


def st_muap(emgfile, sorted_rawemg, timewindow=50):
    """
    Generate spike triggered MUAPs of every MUs.

    Generate single spike triggered (ST) MUs action potentials (MUAPs)
    over the entire spike train of every MUs.

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile.
    sorted_rawemg : dict
        A dict containing the sorted electrodes.
        Every key of the dictionary represents a different column of the
        matrix. Rows are stored in the dict as a pd.DataFrame.
    timewindow : int, default 50
        Timewindow to compute ST MUAPs in milliseconds.

    Returns
    -------
    stmuap : dict
        dict containing a dict of ST MUAPs (pd.DataFrame) for every MUs.
        The pd.DataFrames containing the ST MUAPs are organised based on matrix
        rows (dict) and matrix channels.
        For example, the ST MUAPs of the first MU (0), in the second electrode
        of the first matrix column can be accessed as stmuap[0]["col0"][1].

    See also
    --------
    - sta : computes the STA of every MUs.

    Notes
    -----
    The returned file is called ``stmuap`` for convention.

    Examples
    --------
    Calculate the MUAPs of the differential signal.
    Access the MUAPs of the first MU (number 0), channel 15 that is contained
    in the second matrix column ("col1").

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile=emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ... )
    >>> sd = emg.diff(sorted_rawemg=sorted_rawemg)
    >>> stmuap = emg.st_muap(emgfile=emgfile, sorted_rawemg=sd, timewindow=50)
    >>> stmuap[0]["col1"][15]
               0          1          2   ...        151         152         153
    0   -14.750162 -26.957193   6.103516 ...  23.905434    4.069008  150.553375
    1    -9.155273 -22.379557  12.715660 ...   8.138023    0.000000  133.260086
    2    -4.069010 -12.207031  17.293289 ...  -6.612144    6.612141   74.768066
    3     1.525879  -6.612143  22.379562 ... -25.939949   21.362305  -14.750168
    4     3.051758  -4.577637  24.414062 ... -35.603844   34.586590  -83.923347
    ..         ...        ...        ... ...        ...         ...         ...
    97    9.155273 -24.922688  43.233238 ... -92.569984 -107.320145  -40.181477
    98   -2.543133 -14.241535  28.483074 ...-102.233887  -68.155922  -19.836430
    99  -23.905437 -13.732906  15.767414 ... -89.518234  -42.215984  -10.681152
    100 -52.388512 -20.853680  14.241537 ... -71.716309  -26.448566    0.000000
    101 -61.543785 -16.784668  21.362305 ... -52.388504   -3.560385    6.103516
    """

    # Compute half of the timewindow in samples
    timewindow_samples = round((timewindow / 1000) * emgfile["FSAMP"])
    halftime = round(timewindow_samples / 2)
    tottime = halftime * 2

    # Container of the ST for every MUs
    # {0: {}, 1: {}, 2: {}, 3: {} ...}
    sta_dict = {mu: {} for mu in range(emgfile["NUMBER_OF_MUS"])}

    # Calculate ST on sorted_rawemg for every mu and put it into sta_dict[mu]
    for mu in sta_dict.keys():
        # Check if there are firings in this MU
        if len(emgfile["MUPULSES"][mu]) == 0:
            warnings.warn(f"Empty MU {mu} in st_muap(). It will be set to 0.")

        # Container for the st of each MUs' matrix column.
        sta_dict_cols = {}
        # Get MUPULSES for this MU
        thismups = emgfile["MUPULSES"][mu]
        # Calculate ST for each channel in each column in sorted_rawemg
        for col in sorted_rawemg.keys():
            # Container for the st of each channel (row) in that matrix column.
            sta_dict_crows = {}
            for row in sorted_rawemg[col].columns:
                emg_array = sorted_rawemg[col][row].to_numpy()
                # Container for the pd.DataFrame with MUAPs of each channel.
                crow_muaps = {}
                # Calculate ST using NumPy vectorized operations
                if len(thismups) > 0:  # Manage exception of no firings
                    for pos, pulse in enumerate(thismups):
                        muap = emg_array[pulse - halftime: pulse + halftime]
                        # Avoid incomplete muaps
                        if len(muap) == tottime:
                            crow_muaps[pos] = muap
                else:
                    # If no firings, set STA to zeros (while preserving the
                    # empty channel.
                    if np.all(np.isnan(emg_array)):
                        crow_muaps[0] = np.full((tottime, ), np.nan)
                    else:
                        crow_muaps[0] = np.full((tottime, ), 0)
                sta_dict_crows[row] = pd.DataFrame(crow_muaps)
            sta_dict_cols[col] = sta_dict_crows
        sta_dict[mu] = sta_dict_cols

    return sta_dict


def unpack_sta(sta_mu):
    """
    Build a common pd.DataFrame from the sta_dict containing all the channels.

    Parameters
    ----------
    sta_mu : dict
        A dict containing the STA of a single MU.

    Returns
    -------
    df1 : pd.DataFrame
        A pd.DataFrame containing the STA of the MU
        (including the empty channel).
    keys : list
        The matrix columns (dict keys) of the unpacked sta.

    See also
    --------
    - sta : computes the STA of every MUs.
    - pack_sta : pack the pd.DataFrame containing STA to a dict.
    """

    # Identify the matrix columns
    keys = sta_mu.keys()

    # extract all the pd.DataFrames in a list
    dfs = [sta_mu[key] for key in keys]

    # Merge in a single pd.DataFrame
    df1 = reduce(
        lambda left,
        right: pd.merge(left, right, left_index=True, right_index=True),
        dfs,
    )

    return df1, list(keys)


def pack_sta(df_sta, keys):
    """
    Pack the pd.DataFrame containing STA to a dict.

    Parameters
    ----------
    df_sta : A pd.DataFrame containing the STA of a single MU
        (including the empty channel).
    keys : list
        The matrix columns (dict keys) by which to pack the sta.

    Returns
    -------
    packed_sta : dict
        dict containing STA of the input pd.DataFrame divided by matrix column.
        Dict columns are, for example, "col0", col1", "col2", ...

    See also
    --------
    - sta : computes the STA of every MUs.
    - unpack_sta : build a common pd.DataFrame from the sta dict containing
        all the channels.
    """

    # Detect the number of columns per pd.DataFrame (matrix columns)
    slice = int(np.ceil(len(df_sta.columns) / len(keys)))

    # Pack the sta accordingly
    packed_sta = {
        k: df_sta.iloc[:, slice*p:slice*(p+1)] for p, k in enumerate(keys)
    }

    # packed_sta = {
    #     "col0": df_sta.iloc[:, 0:slice],
    #     "col1": df_sta.iloc[:, slice:slice * 2],
    #     "col2": df_sta.iloc[:, slice * 2: slice * 3],
    #     "col3": df_sta.iloc[:, slice * 3: slice * 4],
    #     "col4": df_sta.iloc[:, slice * 4: slice * 5],
    # }

    return packed_sta


def align_by_xcorr(sta_mu1, sta_mu2, finalduration=0.5):
    """
    Align the STA of 2 MUs by cross-correlation.

    Any pre-processing of the RAW_SIGNAL
    (i.e., normal, differential or double differential)
    can be passed as long as the two inputs have same shape.
    Since the returned STA is cut based on finalduration,
    the input STA should account for this.

    Parameters
    ----------
    sta_mu1 : dict
        A dictionary containing the STA of the first MU.
    sta_mu2 : dict
        A dictionary containing the STA of the second MU.
    finalduration : float, default 0.5
        Duration of the aligned STA compared to the original
        in percent. (e.g., 0.5 corresponds to 50%).

    Returns
    -------
    aligned_sta1 : dict
        A dictionary containing the aligned STA of the first MU with the final
        expected timewindow (duration of sta_mu * finalduration).
    aligned_sta2 : dict
        A dictionary containing the aligned STA of the second MU with the
        final expected timewindow (duration of sta_mu * finalduration).

    See also
    --------
    - sta : computes the STA of every MUs.
    - norm_twod_xcorr : normalised 2-dimensional cross-correlation of STAs of
        two MUs.

    Notes
    -----
    STAs are aligned by a common lag/delay for the entire matrix and not
    channel by channel because this might lead to misleading results.

    Examples
    --------
    Align two MUs with a final duration of 50% the original one.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile=emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ... )
    >>> sta = emg.sta(
    ...     emgfile=emgfile,
    ...     sorted_rawemg=sorted_rawemg,
    ...     timewindow=100,
    ... )
    >>> aligned_sta1, aligned_sta2 = emg.align_by_xcorr(
    ...     sta_mu1=sta[0], sta_mu2=sta[1], finalduration=0.5,
    ... )
    >>> aligned_sta1["col0"]
         0          1          2  ...        10         11         12
    0   NaN -10.711670  -7.008868 ... 21.809900 -33.447262 -21.545408
    1   NaN  -5.584714  -2.380372 ... 22.664387 -33.081059 -18.931072
    2   NaN  -4.262290  -1.139323 ... 23.244226 -33.020020 -17.456057
    3   NaN  -4.638671  -1.078290 ... 23.111980 -34.118645 -18.147787
    4   NaN  -7.405599  -4.018145 ... 22.888189 -35.797115 -22.247314
    ..   ..        ...        ... ...       ...        ...        ...
    97  NaN   6.764731  13.081865 ... 30.954998  39.672852  42.429604
    98  NaN   4.455567  10.467529 ... 31.311037  41.280106  44.403072
    99  NaN   0.356039   6.856283 ... 30.436195  43.701172  46.142574
    100 NaN  -2.960206   4.872639 ... 30.008953  44.342041  46.366371
    101 NaN  -7.008870   1.708984 ... 25.634764  40.100101  43.009445
    """

    if not 0 < finalduration <= 1:
        raise ValueError(
            "finalduration must be greater than 0 and no greater than 1."
        )

    # Obtain a pd.DataFrame for the 2d xcorr without empty column
    # but mantain the original pd.DataFrame with empty column to return the
    # aligned STAs.
    df1, d_keys = unpack_sta(sta_mu1)
    no_nan_sta1 = df1.dropna(axis=1, inplace=False)
    df2, d_keys = unpack_sta(sta_mu2)
    no_nan_sta2 = df2.dropna(axis=1, inplace=False)

    # Compute 2dxcorr to identify a common lag/delay
    normxcorr_df, _ = norm_twod_xcorr(
        no_nan_sta1, no_nan_sta2, mode="same",
    )

    # Detect the time leads or lags from 2dxcorr
    corr_lags = signal.correlation_lags(
        len(no_nan_sta1.index), len(no_nan_sta2.index), mode="same",
    )
    normxcorr_df = normxcorr_df.set_index(corr_lags)
    lag = normxcorr_df.idxmax().median()  # First signal compared to second

    # Limit the lag symmetrically so that enough overlap remains for the final
    # expected duration.
    original_length = len(df1.index)
    finalduration_samples = round(original_length * finalduration)

    lag = int(round(lag))
    max_lag = original_length - finalduration_samples
    lag = int(np.clip(lag, -max_lag, max_lag))

    # Align the signals by removing the non-overlapping samples.
    if lag > 0:
        df1cut = df1.iloc[lag:, :]
        df2cut = df2.iloc[:-lag, :]
    elif lag < 0:
        shift = abs(lag)
        df1cut = df1.iloc[:-shift, :]
        df2cut = df2.iloc[shift:, :]
    else:
        df1cut = df1
        df2cut = df2

    # Cut the signal to respect the final duration
    tocutstart = (len(df1cut.index) - finalduration_samples) // 2
    tocutend = tocutstart + finalduration_samples

    # Derive the stop from the start to guarantee the exact requested length.
    df1cut = df1cut.iloc[tocutstart:tocutend, :].reset_index(drop=True)
    df2cut = df2cut.iloc[tocutstart:tocutend, :].reset_index(drop=True)

    # Convert the STA to the original dict structure
    aligned_sta1 = pack_sta(df1cut, d_keys)
    aligned_sta2 = pack_sta(df2cut, d_keys)

    return aligned_sta1, aligned_sta2


def _tracking_parallel_worker(
    mu_file1,
    number_of_mus_file2,
    sta_emgfile1,
    sta_emgfile2,
    align_muaps,
    exclude_belowthreshold,
    threshold,
):
    """Compare one MU from the first file with every MU from the second."""

    # Dict to fill with the 2d cross-correlation results
    res = {"MU_file1": [], "MU_file2": [], "XCC": []}

    # Compare mu_file1 against all the MUs in file2
    for mu_file2 in range(number_of_mus_file2):
        # First, align the STAs
        if align_muaps:
            aligned_sta1, aligned_sta2 = align_by_xcorr(
                sta_emgfile1[mu_file1],
                sta_emgfile2[mu_file2],
                finalduration=0.5,
            )
        else:
            aligned_sta1 = sta_emgfile1[mu_file1]
            aligned_sta2 = sta_emgfile2[mu_file2]

        # Second, compute 2d cross-correlation
        df1, _ = unpack_sta(aligned_sta1)
        df1.dropna(axis=1, inplace=True)
        df2, _ = unpack_sta(aligned_sta2)
        df2.dropna(axis=1, inplace=True)
        _, normxcorr_max = norm_twod_xcorr(df1, df2, mode="full")

        # Third, fill the tracking_res
        if exclude_belowthreshold is False:
            res["MU_file1"].append(mu_file1)
            res["MU_file2"].append(mu_file2)
            res["XCC"].append(normxcorr_max)

        elif exclude_belowthreshold and normxcorr_max >= threshold:
            res["MU_file1"].append(mu_file1)
            res["MU_file2"].append(mu_file2)
            res["XCC"].append(normxcorr_max)

    return res


# TODO update examples for code="None"
# This function exploits parallel processing for MUAPs alignment and xcorr
def tracking(
    emgfile1,
    emgfile2,
    firings="all",
    derivation="sd",
    timewindow=50,
    threshold=0.8,
    matrixcode="GR08MM1305",
    orientation=180,
    n_rows=None,
    n_cols=None,
    custom_sorting_order=None,
    custom_muaps=None,
    exclude_belowthreshold=True,
    filter=True,
    multiprocessing=True,
    show=False,
    gui=True,
    gui_addrefsig=True,
    gui_refsig_channel=0,
    gui_csv_separator="\t",
    gui_parent=None,
):
    """
    Track MUs across two files comparing the MUAPs' shape and distribution.

    It is also possible to use a convenient GUI for the inspection of the
    obtained MU pairs.

    Parameters
    ----------
    emgfile1 : dict
        The dictionary containing the first emgfile.
    emgfile2 : dict
        The dictionary containing the second emgfile.
    firings : list or str {"all"}, default "all"
        The range of firings to be used for the STA.
        If a MU has less firings than the range, the upper limit
        is adjusted accordingly.

        ``all``
            The STA is calculated over all the firings.

        A list can be passed as [start, stop] e.g., [0, 25]
        to compute the STA on the first 25 firings.
    derivation : str {mono, sd, dd}, default sd
        Whether to compute the sta on the monopolar signal, or on the single or
        double differential derivation.
    timewindow : int, default 50
        Timewindow to compute STA in milliseconds.
    threshold : float, default 0.8
        The 2-dimensional cross-correlation minimum value
        to consider two MUs to be the same. Ranges 0-1.
    matrixcode : str, default "GR08MM1305"
        The code of the matrix used. It can be one of:

        ``GR08MM1305``

        ``GR04MM1305``

        ``GR10MM0808``

        ``Custom order``

        ``None``

        This is necessary to sort the channels in the correct order.
        If matrixcode="None", the electrodes are not sorted.
        In this case, n_rows and n_cols must be specified.
        If "Custom order", the electrodes are sorted based on
        custom_sorting_order.
    orientation : int {0, 180}, default 180
        Orientation in degree of the matrix (same as in OTBiolab).
        E.g. 180 corresponds to the matrix connection toward the user.
        This Parameter is ignored if code=="Custom order" or code=="None".
    n_rows : None or int, default None
        The number of rows of the matrix. This parameter is used to divide the
        channels based on the matrix shape. These are normally inferred by the
        matrix code and must be specified only if code == None.
    n_cols : None or int, default None
        The number of columns of the matrix. This parameter is used to divide
        the channels based on the matrix shape. These are normally inferred by
        the matrix code and must be specified only if code == None.
    custom_sorting_order : None or list, default None
        If code=="Custom order", custom_sorting_order will be used for
        channels sorting. In this case, custom_sorting_order must be a list of
        lists containing the order of the matrix channels.
        Specifically, the number of columns are defined by
        len(custom_sorting_order) while the number of rows by
        len(custom_sorting_order[0]). np.nan can be used to specify empty
        channels. Please refer to the Examples section for the structure of
        the custom sorting order.
    custom_muaps : None or list, default None
        With this parameter, it is possible to perform MUs tracking on MUAPs
        computed with custom techniques. If this parameter is None (default),
        MUs tracking is performed on the MUAPs computed via spike triggered
        averaging. Otherwise, it is possible to pass a list of 2 dictionaries
        containing the MUAPs of the MUs from 2 different files. These
        dictionaries should be structured as the output of the ``sta``
        function. If custom MUAPs are passed, all the previous parameters
        (except for ``emgfile1``, ``emgfile2`` and ``threshold`` can be
        ignored).
        If custom MUAPs are provided, these are not aligned by the algorithm,
        contrary to what is done for MUAPs obtained via spike triggered
        averaging.
    exclude_belowthreshold : bool, default True
        Whether to exclude results with XCC below threshold.
    filter : bool, default True
        If true, when the same MU has a match of XCC > threshold with
        multiple MUs, only the match with the highest XCC is returned.
    multiprocessing : bool, default True
        If True (default) parallel processing will be used to reduce execution
        time.
    show : bool, default False
        Whether to plot the STA of pairs of MUs with XCC above threshold. Set
        to False (default) when gui=True to avoid postponing the GUI execution.
        If show=True and gui=True, the GUI will be executed after closing all
        the figures.
    gui : bool, default True
        If True (default) a GUI for the visual inspection and manual selection
        of the tracking results will be called.
    gui_addrefsig : bool, default True
        If True, the REF_SIGNAL is plotted in front of the IDR with a
        separated y-axes. This is used only when gui=True.
    gui_refsig_channel : int or str, Default 0
        The name of the reference signal channel (dataframe column) to plot.
    gui_csv_separator : str, default "\t"
        The field delimiter used by the GUI to create the .csv copied to the
        clipboard. This is used only when gui=True.
    gui_parent : QWidget or None, default None
        Optional Qt parent used when embedding the tracking GUI.

    Returns
    -------
    tracking_res : pd.DataFrame
        The results of the tracking including the MU from file 1,
        MU from file 2 and the normalised cross-correlation value (XCC).
        If gui=True, an additional column indicating the inclusion/exclusion
        of the MUs pairs will also be present in tracking_res.

    See also
    --------
    - sta : computes the STA of every MUs.
    - norm_twod_xcorr : normalised 2-dimensional cross-correlation of STAs of
        two MUs.
    - Tracking_gui : GUI for the visual inspection and manual selection of the
    tracking results (directly callable from the tracking function).
    - remove_duplicates_between : remove duplicated MUs across two different
        files based on STA.

    Notes
    -----
    Parallel processing can significantly improve performance compared to
    serial processing. In this function, parallel processing has been
    implemented for the tasks involving 2-dimensional cross-correlation.

    Examples
    --------
    Track MUs between two OPENHDEMG (.json) files and inspect the results with
    a convenient GUI.

    >>> import openhdemg.library as emg
    >>> emgfile1 = emg.askopenfile(filesource="OPENHDEMG")
    >>> emgfile2 = emg.askopenfile(filesource="OPENHDEMG")
    >>> tracking_res = emg.tracking(
    ...     emgfile1=emgfile1,
    ...     emgfile2=emgfile2,
    ...     firings="all",
    ...     derivation="sd",
    ...     timewindow=50,
    ...     threshold=0.8,
    ...     matrixcode="GR08MM1305",
    ...     orientation=180,
    ...     filter=True,
    ...     show=False,
    ...     gui=True,
    ... )

    Track MUs between two OTB files and show the filtered results.

    >>> import openhdemg.library as emg
    >>> emgfile1 = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> emgfile2 = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> tracking_res = emg.tracking(
    ...     emgfile1=emgfile1,
    ...     emgfile2=emgfile2,
    ...     firings="all",
    ...     derivation="sd",
    ...     timewindow=50,
    ...     threshold=0.8,
    ...     matrixcode="GR08MM1305",
    ...     orientation=180,
    ...     n_rows=None,
    ...     n_cols=None,
    ...     exclude_belowthreshold=True,
    ...     filter=True,
    ...     show=False,
    ...     gui=False,
    ... )
        MU_file1  MU_file2       XCC
    0          0         3  0.820068
    1          2         4  0.860272
    2          4         8  0.857346
    3          5         0  0.878373
    4          6         9  0.877321
    5          7         1  0.823371
    6          9        13  0.873388
    7         11         5  0.862537
    8         19        10  0.802635
    9         21        14  0.896419
    10        22        16  0.836356

    Track MUs between two files where channels are sorted with a custom order.

    >>> import openhdemg.library as emg
    >>> emgfile1 = emg.askopenfile(filesource="CUSTOMCSV")
    >>> emgfile2 = emg.askopenfile(filesource="CUSTOMCSV")
    >>> custom_sorting_order = [
    ...     [63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52,     51,],
    ...     [38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49,     50,],
    ...     [37, 36, 35, 34, 33, 32, 31, 30, 29, 28, 27, 26,     25,],
    ...     [12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23,     24,],
    ...     [11, 10,  9,  8,  7,  6,  5,  4,  3,  2,  1,  0, np.nan,],
    ... ]  # 13 rows and 5 columns
    >>> tracking_res = emg.tracking(
    ...     emgfile1=emgfile1,
    ...     emgfile2=emgfile2,
    ...     firings="all",
    ...     derivation="sd",
    ...     timewindow=50,
    ...     threshold=0.8,
    ...     matrixcode="Custom order",
    ...     orientation=180,
    ...     n_rows=None,
    ...     n_cols=None,
    ...     custom_sorting_order=custom_sorting_order,
    ...     exclude_belowthreshold=True,
    ...     filter=True,
    ...     show=False,
    ...     gui=False,
    ... )
    """

    # Obtain STAs
    if not isinstance(custom_muaps, list):
        # Sort the rawemg for the STAs
        emgfile1_sorted = sort_rawemg(
            emgfile1,
            code=matrixcode,
            orientation=orientation,
            n_rows=n_rows,
            n_cols=n_cols,
            custom_sorting_order=custom_sorting_order,
        )
        emgfile2_sorted = sort_rawemg(
            emgfile2,
            code=matrixcode,
            orientation=orientation,
            n_rows=n_rows,
            n_cols=n_cols,
            custom_sorting_order=custom_sorting_order,
        )

        # Calculate the derivation if needed
        if derivation == "mono":
            pass
        elif derivation == "sd":
            emgfile1_sorted = diff(sorted_rawemg=emgfile1_sorted)
            emgfile2_sorted = diff(sorted_rawemg=emgfile2_sorted)
        elif derivation == "dd":
            emgfile1_sorted = double_diff(sorted_rawemg=emgfile1_sorted)
            emgfile2_sorted = double_diff(sorted_rawemg=emgfile2_sorted)
        else:
            raise ValueError(
                "derivation can be one of 'mono', 'sd', 'dd'. "
                f"{derivation} was passed instead."
            )

        # Get the STAs
        sta_emgfile1 = sta(
            emgfile1,
            emgfile1_sorted,
            firings=firings,
            timewindow=timewindow * 2,
        )
        sta_emgfile2 = sta(
            emgfile2,
            emgfile2_sorted,
            firings=firings,
            timewindow=timewindow * 2,
        )

    # Obtain custom MUAPs
    else:
        if len(custom_muaps) == 2:
            sta_emgfile1 = custom_muaps[0]
            sta_emgfile2 = custom_muaps[1]
            if not isinstance(sta_emgfile1, dict):
                raise ValueError("custom_muaps[0] is not a dictionary")
            if not isinstance(sta_emgfile2, dict):
                raise ValueError("custom_muaps[1] is not a dictionary")
        else:
            raise ValueError("custom_muaps is not a list of two dictionaries")

    print("\nTracking started:")

    align_muaps = not isinstance(custom_muaps, list)
    worker_args = (
        emgfile2["NUMBER_OF_MUS"],
        sta_emgfile1,
        sta_emgfile2,
        align_muaps,
        exclude_belowthreshold,
        threshold,
    )

    if multiprocessing:
        try:
            # Start parallel execution
            res = Parallel(n_jobs=-1, verbose=1)(
                delayed(_tracking_parallel_worker)(mu_file1, *worker_args)
                for mu_file1 in range(emgfile1["NUMBER_OF_MUS"])
            )
            print("\n")
        finally:
            get_reusable_executor().shutdown(wait=True, kill_workers=True)

    else:
        # Start serial execution
        t0 = time.time()

        res = []
        for pos, mu_file1 in enumerate(range(emgfile1["NUMBER_OF_MUS"])):
            res.append(_tracking_parallel_worker(mu_file1, *worker_args))
            # Show progress
            t1 = time.time()
            print(
                f"Done {pos+1} out of {emgfile1['NUMBER_OF_MUS']} | " +
                f"Elapsed time: {round(t1-t0, 2)} Sec",
            )
        print("\n")

    # Initialise the expected columns for zero-MU inputs. When results are
    # available, the first worker DataFrame replaces this empty container.
    tracking_res = pd.DataFrame(columns=["MU_file1", "MU_file2", "XCC"])
    for pos, i in enumerate(res):
        if pos == 0:
            tracking_res = pd.DataFrame(i)
        else:
            new_tracking_res = pd.DataFrame(i)
            # Check for empty df
            if tracking_res.empty and not new_tracking_res.empty:
                tracking_res = new_tracking_res
            if not tracking_res.empty and not new_tracking_res.empty:
                tracking_res = pd.concat([tracking_res, new_tracking_res])
    tracking_res.reset_index(drop=True, inplace=True)

    # Filter the results
    if filter:
        # Sort file by MUs in file 1 and XCC to have first the highest XCC
        tracking_res = tracking_res.sort_values(
            by=["MU_file1", "XCC"], ascending=False,
        )

        # Get unique MUs from file 1
        unique = tracking_res["MU_file1"].unique()

        res_unique = pd.DataFrame(columns=tracking_res.columns)

        # Get the combo uf unique MUs from file 1 with MUs from file 2
        for pos, mu1 in enumerate(unique):
            this_res = tracking_res[tracking_res["MU_file1"] == mu1]
            # Fill the result df with the first row (highest XCC)
            res_unique.loc[pos, :] = this_res.iloc[0, :]

        # Now repeat the task with MUs from file 2
        tracking_res = res_unique.sort_values(
            by=["MU_file2", "XCC"], ascending=False
        )
        unique = tracking_res["MU_file2"].unique()
        res_unique = pd.DataFrame(columns=tracking_res.columns)
        for pos, mu2 in enumerate(unique):
            this_res = tracking_res[tracking_res["MU_file2"] == mu2]
            res_unique.loc[pos, :] = this_res.iloc[0, :]

        tracking_res = res_unique.sort_values(by=["MU_file1"])

    else:
        # Sort file by MUs in file 1 and XCC to have first the highest XCC
        tracking_res = tracking_res.sort_values(
            by=["MU_file1", "XCC"], ascending=[True, False],
        )

    # Print the full results
    convert_dict = {"MU_file1": int, "MU_file2": int, "XCC": float}
    tracking_res = tracking_res.astype(convert_dict)
    tracking_res.reset_index(drop=True, inplace=True)
    text = "Filtered tracking results:\n\n" if filter else "Total tracking results:\n\n"
    pd.set_option("display.max_rows", None)
    print(text, tracking_res, "\n")
    pd.reset_option("display.max_rows")

    # Plot the MUs pairs
    if show:
        for ind in tracking_res.index:
            if tracking_res["XCC"].loc[ind] >= threshold:
                # Align STA
                if not isinstance(custom_muaps, list):
                    aligned_sta1, aligned_sta2 = align_by_xcorr(
                        sta_emgfile1[tracking_res["MU_file1"].loc[ind]],
                        sta_emgfile2[tracking_res["MU_file2"].loc[ind]],
                        finalduration=0.5,
                    )
                else:
                    aligned_sta1 = sta_emgfile1[tracking_res["MU_file1"].loc[ind]]
                    aligned_sta2 = sta_emgfile2[tracking_res["MU_file2"].loc[ind]]

                title = "MUAPs from MU '{}' in file 1 and MU '{}' in file 2, XCC = {}".format(
                    tracking_res["MU_file1"].loc[ind],
                    tracking_res["MU_file2"].loc[ind],
                    round(tracking_res["XCC"].loc[ind], 2),
                )
                plot_muaps(
                    sta_dict=[aligned_sta1, aligned_sta2],
                    title=title,
                    showimmediately=False
                )

        plt.show()

    # Call the GUI and return the tracking_res
    if gui:
        # Check if no pairs have been detected
        if tracking_res.empty:
            return tracking_res

        tracking_gui = run_xcorr_muaps_tracking_gui(
            emgfile1=emgfile1,
            emgfile2=emgfile2,
            tracking_res=tracking_res,
            sta_emgfile1=sta_emgfile1,
            sta_emgfile2=sta_emgfile2,
            align_muaps=False if isinstance(custom_muaps, list) else True,
            addrefsig=gui_addrefsig,
            refsig_channel=gui_refsig_channel,
            csv_separator=gui_csv_separator,
            parent=gui_parent,
        )

        # Transfer the result out of the closed Qt window. Nuitka may retain
        # that window through compiled signal slots.
        return tracking_gui.take_tracking_res()

    else:
        return tracking_res


class Tracking_gui():
    """
    The class Tracking_gui has been deprecated. Please use the function
    run_xcorr_muaps_tracking_gui instead.
    """
    def __init__(
        self,
        emgfile1,
        emgfile2,
        tracking_res,
        sta_emgfile1,
        sta_emgfile2,
        align_muaps=True,
        addrefsig=True,
        refsig_channel=0,
        csv_separator="\t",
    ):

        warnings.warn(
            self.__doc__.replace("\n", " "), DeprecationWarning, stacklevel=2,
        )
        self.window = run_xcorr_muaps_tracking_gui(
            emgfile1,
            emgfile2,
            tracking_res,
            sta_emgfile1,
            sta_emgfile2,
            align_muaps=align_muaps,
            addrefsig=addrefsig,
            refsig_channel=refsig_channel,
            csv_separator=csv_separator,
        )
        # For backward compatibility
        self.tracking_res = self.window.take_tracking_res()

    def get_results(self):
        # Get the edited tracking_res

        return self.tracking_res


def run_xcorr_muaps_tracking_gui(
    emgfile1,
    emgfile2,
    tracking_res,
    sta_emgfile1,
    sta_emgfile2,
    align_muaps=True,
    addrefsig=True,
    refsig_channel=0,
    csv_separator="\t",
    parent=None,
):
    """
    Run the Graphical User Interface for the visual inspection and validation
    of the tracking results.

    Please note that this GUI can also be run directly from the ``tracking()``
    function.

    Parameters
    ----------
    emgfile1 : dict
        The dictionary containing the first emgfile.
    emgfile2 : dict
        The dictionary containing the second emgfile.
    tracking_res : pd.DataFrame
        The results of the tracking including the MU from file 1,
        MU from file 2 and the normalised cross-correlation value (XCC).
        This is obtained with the function `tracking()`.
    sta_emgfile1 : dict
        dict containing a dict of STA (pd.DataFrame) for every MUs from
        emgfile1. This is obtained with the function `sta()`.
    sta_emgfile2 : dict
        dict containing a dict of STA (pd.DataFrame) for every MUs from
        emgfile2. This is obtained with the function `sta()`.
    align_muaps : bool, default True
        Whether to align the MUAPs before plotting. If true, the visualised
        MUAPs time window will be 1/2 of the original (because the maximum
        allowed shift during MUAPs alignment is 50%).
    addrefsig : bool, default True
        If True, the REF_SIGNAL is plotted in front of the IDR with a
        separated y-axes.
    refsig_channel : int or str, Default 0
        The name of the reference signal channel (dataframe column) to plot.
    csv_separator : str, default "\t"
        The field delimiter used to create the .csv copied to the clipboard.
    parent : QWidget or None, default None
        Optional parent used when embedding the tracking window.

    Returns
    -------
    QtWidget
        A closed QMainWindow. Call ``take_tracking_res()`` to transfer the
        edited result DataFrame.

    See also
    --------
    - XCORR_MUAPs_Tracking_gui : GUI for visual inspection and validation of
        the tracking results.
    - tracking : Track MUs across two files comparing the MUAPs' shape and
        distribution.

    Examples
    --------
    Track MUs between two files.

    >>> import openhdemg.library as emg
    >>> emgfile_1 = emg.askopenfile(filesource="OPENHDEMG")
    >>> emgfile_2 = emg.askopenfile(filesource="OPENHDEMG")
    >>> tracking_res = emg.tracking(
    ...     emgfile_1, emgfile_2, timewindow=50, gui=False,
    ... )

    Obtain required variables for Tracking_gui(). Pay attention to use the
    same derivation specified during tracking and to use an appropriate MUAPs
    timewindow, according to the align_muaps option in Tracking_gui().

    >>> sorted_rawemg_1 = emg.sort_rawemg(emgfile_1)
    >>> sorted_rawemg_1 = emg.diff(sorted_rawemg_1)
    >>> sta_dict_1 = emg.sta(emgfile_1, sorted_rawemg_1, timewindow=100)
    >>> sorted_rawemg_2 = emg.sort_rawemg(emgfile_2)
    >>> sorted_rawemg_2 = emg.diff(sorted_rawemg_2)
    >>> sta_dict_2 = emg.sta(emgfile_2, sorted_rawemg_2, timewindow=100)

    Inspect the tracking results with a convenient GUI.

    >>> gui = emg.run_xcorr_muaps_tracking_gui(
    ...     emgfile1=emgfile_1,
    ...     emgfile2=emgfile_2,
    ...     tracking_res=tracking_res,
    ...     sta_emgfile1=sta_dict_1,
    ...     sta_emgfile2=sta_dict_2,
    ...     align_muaps=True,
    ...     addrefsig=True,
    ... )

    Return the updated results for further use in the code.

    >>> updated_results = gui.take_tracking_res()
        MU_file1  MU_file2       XCC Inclusion
    0          0         2  0.897364  Excluded
    1          1         0  0.947486  Included
    2          2         1  0.923901  Included
    3          4         8  0.893922  Included

    ![](md_graphics/docstrings/muap/xcorr_muaps_tracking_gui.png)
    """

    _app, _, path_to_icon = check_app()

    # Execute in blocking mode
    window = XCORR_MUAPs_Tracking_gui(
        emgfile1,
        emgfile2,
        tracking_res,
        sta_emgfile1,
        sta_emgfile2,
        align_muaps=align_muaps,
        addrefsig=addrefsig,
        refsig_channel=refsig_channel,
        csv_separator=csv_separator,
        path_to_icon=path_to_icon,
        parent=parent,
    )
    run_window_blocking(
        window,
        window.xcorr_muaps_tracking_gui_window_closed,
    )

    return window


class XCORR_MUAPs_Tracking_gui(QMainWindow):
    """
    GUI for visual inspection and validation of the tracking results.

    Check the implementation of ``run_xcorr_muaps_tracking_gui()`` to see how
    it can be used. It is always suggested to call the
    ``XCORR_MUAPs_Tracking_gui`` from ``run_xcorr_muaps_tracking_gui()``
    instead of directly running its instance, as this is also managing the
    ``QApplication``.

    Parameters
    ----------
    emgfile1 : dict
        The dictionary containing the first emgfile.
    emgfile2 : dict
        The dictionary containing the second emgfile.
    tracking_res : pd.DataFrame
        The results of the tracking including the MU from file 1,
        MU from file 2 and the normalised cross-correlation value (XCC).
        This is obtained with the function `tracking()`.
    sta_emgfile1 : dict
        dict containing a dict of STA (pd.DataFrame) for every MUs from
        emgfile1. This is obtained with the function `sta()`.
    sta_emgfile2 : dict
        dict containing a dict of STA (pd.DataFrame) for every MUs from
        emgfile2. This is obtained with the function `sta()`.
    align_muaps : bool, default True
        Whether to align the MUAPs before plotting. If true, the visualised
        MUAPs time window will be 1/2 of the original (because the maximum
        allowed shift during MUAPs alignment is 50%).
    addrefsig : bool, default True
        If True, the REF_SIGNAL is plotted in front of the IDR with a
        separated y-axes.
    refsig_channel : int or str, Default 0
        The name of the reference signal channel (dataframe column) to plot.
    csv_separator : str, default "\t"
        The field delimiter used to create the .csv copied to the clipboard.
    path_to_icon : None or str, default None
        The path to the window icon. Use none if this widget inherits from a
        parent.
    parent : QWidget or None, default None
        Optional parent used when embedding the tracking window.

    Attributes
    ----------
    tracking_res : pd.DataFrame
        The dataframe containing the tracked pairs, the XCC value and the
        inclusion state. Call :meth:`take_tracking_res` after the window closes
        to transfer ownership to the caller.

    Signals
    -------
    - xcorr_muaps_tracking_gui_window_closed : Qt Signal. Emitted when the
        XCORR_MUAPs_Tracking_gui window is closed by the user. Can be used to
        block code execution until the window is closed.

    See also
    --------
    - run_xcorr_muaps_tracking_gui : Run the GUI for visually inspecting the
        results of MUAPs tracking.
    - tracking : Track MUs across two files comparing the MUAPs' shape and
        distribution.
    """

    # Signals
    # Emitted when window is closed
    xcorr_muaps_tracking_gui_window_closed = Signal()

    def __init__(
        self,
        emgfile1,
        emgfile2,
        tracking_res,
        sta_emgfile1,
        sta_emgfile2,
        align_muaps=True,
        addrefsig=True,
        refsig_channel=0,
        csv_separator="\t",
        path_to_icon=None,
        parent=None,
    ):

        # Define needed variables
        self._cleaned_up = False
        self.emgfile1 = emgfile1
        self.emgfile2 = emgfile2
        self.tracking_res = tracking_res
        self.sta_emgfile1 = sta_emgfile1
        self.sta_emgfile2 = sta_emgfile2
        self.align_muaps = align_muaps
        self.addrefsig = addrefsig
        self.refsig_channel = refsig_channel
        self.csv_separator = csv_separator

        # Add included/excluded label to self.tracking_res
        self.tracking_res = self.tracking_res.assign(
            Inclusion="Included",
        ).astype({"Inclusion": str})

        # Set up the GUI
        super().__init__(parent)
        self.setWindowTitle("Validation of XCORR MUAPs tracking results")
        if path_to_icon is not None:
            icon = QIcon(path_to_icon)
            self.setWindowIcon(icon)

        # Place a status bar to enable grip
        self.status_bar = self.statusBar()
        self.status_bar.setSizeGripEnabled(True)

        # Figures placeholder
        self.figure_muaps = None
        self.figure_idr1 = None
        self.figure_idr2 = None

        # --- Create central widget ---
        # Top control bar with labels and widgets
        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 0, 0, 0)
        rows_width = 150

        label = QLabel("Pair of MUs to visualise: ")
        label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        controls_row.addWidget(label)

        self.combo_mupair = QComboBox()
        self.combo_mupair.setFixedWidth(rows_width)
        pairs_names = [str(n) for n in self.tracking_res.index]
        self.combo_mupair.addItems(pairs_names)
        controls_row.addWidget(self.combo_mupair)

        controls_row.addStretch()

        self.included_label = QLabel("INCLUDED")
        self.included_label.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
        self.included_label.setFixedWidth(rows_width)
        controls_row.addWidget(self.included_label)

        self.include_button = QPushButton("Include / Exclude")
        self.include_button.setFixedWidth(rows_width)
        controls_row.addWidget(self.include_button)

        self.copy_button = QPushButton("Copy results")
        self.copy_button.setFixedWidth(rows_width)
        controls_row.addWidget(self.copy_button)

        # Connect top widgets
        self.combo_mupair.currentTextChanged.connect(self.gui_plot)
        self.include_button.clicked.connect(self.include_exclude)
        self.copy_button.clicked.connect(self.copy_to_clipboard)

        # Combine into a top widget to prevent vertical expansion
        top_widget = QWidget()
        top_widget.setLayout(controls_row)
        top_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        # Create complex container for the 3 figures.
        self.muaps_canvas = FigureCanvasQTAgg()
        self.idr1_canvas = FigureCanvasQTAgg()
        self.idr2_canvas = FigureCanvasQTAgg()

        self.v_canvas_layout = QVBoxLayout()
        self.v_canvas_layout.addWidget(self.idr1_canvas, stretch=1)
        self.v_canvas_layout.addWidget(self.idr2_canvas, stretch=1)
        self.h_canvas_layout = QHBoxLayout()
        self.h_canvas_layout.addWidget(self.muaps_canvas, stretch=2)
        self.h_canvas_layout.addLayout(self.v_canvas_layout, stretch=1)
        self.h_canvas_layout.setContentsMargins(0, 0, 0, 0)

        # Add to main layout
        cw_container = QWidget()
        cw_layout = QVBoxLayout()
        cw_layout.addWidget(top_widget)
        cw_layout.addLayout(self.h_canvas_layout)
        cw_container.setLayout(cw_layout)
        self.setCentralWidget(cw_container)

        # --- Create bottom dock widget ---
        self.text_box = QPlainTextEdit()
        self.text_box.setReadOnly(True)
        self.text_box.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("Courier New")
        font.setStyleHint(QFont.Monospace)
        self.text_box.setFont(font)
        self.text_box.setPlainText(
            self.tracking_res.to_string(float_format="%.2f")
        )

        dock = QDockWidget("Output")
        dock.setContentsMargins(5, 0, 5, 0)
        dock.setWidget(self.text_box)
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        dock.setFeatures(
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
        )
        dock.setMinimumHeight(150)

        # Display the first MU
        self.gui_plot(self.combo_mupair.currentText())

    def clear_figure_and_canvas(self, delete_canvases=False):
        """Release current Figures and optionally destroy their canvases."""

        canvases = (
            getattr(self, "muaps_canvas", None),
            getattr(self, "idr1_canvas", None),
            getattr(self, "idr2_canvas", None),
        )
        for canvas in canvases:
            release_canvas_figure(canvas)

        self.figure_muaps = None
        self.figure_idr1 = None
        self.figure_idr2 = None

        if delete_canvases:
            close_and_delete_widget(
                self.muaps_canvas,
                self.h_canvas_layout,
                release_figure=True,
            )
            close_and_delete_widget(
                self.idr1_canvas,
                self.v_canvas_layout,
                release_figure=True,
            )
            close_and_delete_widget(
                self.idr2_canvas,
                self.v_canvas_layout,
                release_figure=True,
            )
            self.muaps_canvas = None
            self.idr1_canvas = None
            self.idr2_canvas = None

        # Force garbage collection to fasten memory cleanup
        gc.collect()

    def highlight_row(self, row_number):
        # Clear previous formatting
        cursor = self.text_box.textCursor()
        cursor.select(QTextCursor.Document)
        clear_format = QTextCharFormat()
        cursor.setCharFormat(clear_format)

        # Highlight the target line
        cursor.movePosition(QTextCursor.Start)
        for _ in range(row_number + 1):
            cursor.movePosition(QTextCursor.Down)

        cursor.select(QTextCursor.LineUnderCursor)
        fmt = QTextCharFormat()
        fmt.setBackground(QColor("yellow"))
        cursor.setCharFormat(fmt)

    def gui_plot(self, text):
        # Display the MUAPs and IDR.

        # Free memory
        self.clear_figure_and_canvas()

        # Update the textbox highlight
        pair = int(text)
        self.highlight_row(pair)

        # Update the inclusion_label
        if self.tracking_res.loc[pair, "Inclusion"] == "Excluded":
            self.included_label.setText("EXCLUDED")
            self.included_label.setStyleSheet("color: red;")
        else:
            self.included_label.setText("INCLUDED")
            self.included_label.setStyleSheet("color: green;")

        # Get MUs number
        mu1 = int(self.tracking_res["MU_file1"].loc[pair])
        mu2 = int(self.tracking_res["MU_file2"].loc[pair])

        # MUAPs figure
        if self.align_muaps:
            aligned_sta1, aligned_sta2 = align_by_xcorr(
                    self.sta_emgfile1[mu1],
                    self.sta_emgfile2[mu2],
                    finalduration=0.5,
                )
            self.figure_muaps = plot_muaps(
                sta_dict=[aligned_sta1, aligned_sta2],
                title="",
                figsize=[20, 15],
                showimmediately=False,
                tight_layout=True,
                use_plt=False,
            )
        else:
            self.figure_muaps = plot_muaps(
                sta_dict=[self.sta_emgfile1[mu1], self.sta_emgfile2[mu2]],
                title="",
                figsize=[20, 15],
                showimmediately=False,
                tight_layout=True,
                use_plt=False,
            )

        set_canvas_figure(self.muaps_canvas, self.figure_muaps)

        # Display IDR mu1 figure
        self.figure_idr1 = plot_idr(
            emgfile=self.emgfile1,
            munumber=mu1,
            addrefsig=self.addrefsig,
            refsig_channel=self.refsig_channel,
            figsize=[15, 9],
            showimmediately=False,
            tight_layout=True,
            line2d_kwargs_ax1={"markersize": 7},
            axes_kwargs={"labels": {"title": "File 1"}},
            use_plt=False,
        )

        set_canvas_figure(self.idr1_canvas, self.figure_idr1)

        # Display IDR mu2 figure
        self.figure_idr2 = plot_idr(
            emgfile=self.emgfile2,
            munumber=mu2,
            addrefsig=self.addrefsig,
            refsig_channel=self.refsig_channel,
            figsize=[15, 9],
            showimmediately=False,
            tight_layout=True,
            line2d_kwargs_ax1={
                "color": plt.get_cmap("tab10")(1), "markersize": 7,
            },
            axes_kwargs={"labels": {"title": "File 2"}},
            use_plt=False,
        )

        set_canvas_figure(self.idr2_canvas, self.figure_idr2)

    def include_exclude(self):
        # Include or exclude the current MU pair

        # Check if the current pair is included or excluded and update label
        pair = int(self.combo_mupair.currentText())
        if self.tracking_res.loc[pair, "Inclusion"] == "Included":
            self.tracking_res.loc[pair, "Inclusion"] = "Excluded"
            self.included_label.setText("EXCLUDED")
            self.included_label.setStyleSheet("color: red;")
        else:
            self.tracking_res.loc[pair, "Inclusion"] = "Included"
            self.included_label.setText("INCLUDED")
            self.included_label.setStyleSheet("color: green;")

        # Update table
        self.text_box.setPlainText(
            self.tracking_res.to_string(float_format="%.2f")
        )
        self.highlight_row(pair)

    def copy_to_clipboard(self):
        # Copy the dataframe to clipboard in csv format.

        self.tracking_res.to_clipboard(excel=True, sep=self.csv_separator)

    def get_results(self):
        # Get the edited tracking_res.

        msg = (
            "the method 'get_results()' is deprecated. Please access the " +
            "results via the class attribute 'self.tracking_res' (e.g., " +
            "results = gui.tracking_res)"
        )
        warnings.warn(msg, DeprecationWarning, stacklevel=2)

        return self.tracking_res

    def take_tracking_res(self):
        """Transfer the edited tracking results out of the closed window."""

        if self.tracking_res is None:
            raise RuntimeError(
                "The tracking results are unavailable or were already "
                "retrieved."
            )

        tracking_res = self.tracking_res
        self.tracking_res = None
        self.cleanup(preserve_tracking_res=False)

        try:
            self.setParent(None)
            self.deleteLater()
        except RuntimeError:
            pass

        return tracking_res

    def cleanup(self, preserve_tracking_res=True):
        """Release plotting objects and input data retained by the window."""

        if self._cleaned_up:
            if not preserve_tracking_res:
                self.tracking_res = None
            return
        self._cleaned_up = True

        combo = getattr(self, "combo_mupair", None)
        if combo is not None:
            try:
                combo.currentTextChanged.disconnect(self.gui_plot)
            except (RuntimeError, TypeError):
                pass

        include_button = getattr(self, "include_button", None)
        if include_button is not None:
            try:
                include_button.clicked.disconnect(self.include_exclude)
            except (RuntimeError, TypeError):
                pass

        copy_button = getattr(self, "copy_button", None)
        if copy_button is not None:
            try:
                copy_button.clicked.disconnect(self.copy_to_clipboard)
            except (RuntimeError, TypeError):
                pass

        self.clear_figure_and_canvas(delete_canvases=True)

        text_box = getattr(self, "text_box", None)
        if text_box is not None:
            try:
                text_box.clear()
            except RuntimeError:
                pass

        self.emgfile1 = None
        self.emgfile2 = None
        self.sta_emgfile1 = None
        self.sta_emgfile2 = None
        self.combo_mupair = None
        self.include_button = None
        self.copy_button = None
        self.included_label = None
        self.text_box = None
        self.status_bar = None

        if not preserve_tracking_res:
            self.tracking_res = None

        gc.collect()

    def closeEvent(self, event):
        # Ask user whether to exit and clear memory
        reply = QMessageBox.question(
            self,
            "Exit tracking validation?",
            "The validated tracking results will be returned to the caller.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply == QMessageBox.No:
            event.ignore()
            return

        self.cleanup(preserve_tracking_res=True)

        # Emit a closing signal
        self.xcorr_muaps_tracking_gui_window_closed.emit()

        # Always call the base method to ensure normal closing behavior
        super().closeEvent(event)


def remove_duplicates_between(
    emgfile1,
    emgfile2,
    firings="all",
    derivation="sd",
    timewindow=50,
    threshold=0.9,
    matrixcode="GR08MM1305",
    orientation=180,
    n_rows=None,
    n_cols=None,
    custom_sorting_order=None,
    custom_muaps=None,
    filter=True,
    multiprocessing=True,
    show=False,
    gui=True,
    gui_addrefsig=True,
    gui_refsig_channel=0,
    gui_csv_separator="\t",
    which="munumber",
    custom_tracking_res=None,
    gui_parent=None,
):
    """
    Remove duplicated MUs across two different files based on STA.

    Parameters
    ----------
    emgfile1 : dict
        The dictionary containing the first emgfile.
    emgfile2 : dict
        The dictionary containing the second emgfile.
    firings : list or str {"all"}, default "all"
        The range of firings to be used for the STA.
        If a MU has less firings than the range, the upper limit
        is adjusted accordingly.

        ``all``
            The STA is calculated over all the firings.

        A list can be passed as [start, stop] e.g., [0, 25]
        to compute the STA on the first 25 firings.
    derivation : str {mono, sd, dd}, default sd
        Whether to compute the sta on the monopolar signal, or on the single or
        double differential derivation.
    timewindow : int, default 50
        Timewindow to compute STA in milliseconds.
    threshold : float, default 0.9
        The 2-dimensional cross-correlation minimum value
        to consider two MUs to be the same. Ranges 0-1.
    matrixcode : str, default "GR08MM1305"
        The code of the matrix used. It can be one of:

        ``GR08MM1305``

        ``GR04MM1305``

        ``GR10MM0808``

        ``Custom order``

        ``None``

        This is necessary to sort the channels in the correct order.
        If matrixcode="None", the electrodes are not sorted.
        In this case, n_rows and n_cols must be specified.
        If "Custom order", the electrodes are sorted based on
        custom_sorting_order.
    orientation : int {0, 180}, default 180
        Orientation in degree of the matrix (same as in OTBiolab).
        E.g. 180 corresponds to the matrix connection toward the user.
        This Parameter is ignored if code=="Custom order" or code=="None".
    n_rows : None or int, default None
        The number of rows of the matrix. This parameter is used to divide the
        channels based on the matrix shape. These are normally inferred by the
        matrix code and must be specified only if code == None.
    n_cols : None or int, default None
        The number of columns of the matrix. This parameter is used to divide
        the channels based on the matrix shape. These are normally inferred by
        the matrix code and must be specified only if code == None.
    custom_sorting_order : None or list, default None
        If code=="Custom order", custom_sorting_order will be used for
        channels sorting. In this case, custom_sorting_order must be a list of
        lists containing the order of the matrix channels.
        Specifically, the number of columns are defined by
        len(custom_sorting_order) while the number of rows by
        len(custom_sorting_order[0]). np.nan can be used to specify empty
        channels. Please refer to the Examples section for the structure of
        the custom sorting order.
    custom_muaps : None or list, default None
        With this parameter, it is possible to perform MUs tracking on MUAPs
        computed with custom techniques. If this parameter is None (default),
        MUs tracking is performed on the MUAPs computed via spike triggered
        averaging. Otherwise, it is possible to pass a list of 2 dictionaries
        containing the MUAPs of the MUs from 2 different files. These
        dictionaries should be structured as the output of the ``sta``
        function. If custom MUAPs are passed, all the previous parameters
        (except for ``emgfile1`` and ``emgfile2`` can be ignored).
        If custom MUAPs are provided, these are not aligned by the algorithm,
        contrary to what is done for MUAPs obtained via spike triggered
        averaging.
    filter : bool, default True
        If true, when the same MU has a match of XCC > threshold with
        multiple MUs, only the match with the highest XCC is returned.
    multiprocessing : bool, default True
        If True (default) parallel processing will be used to reduce execution
        time.
    show : bool, default False
        Whether to plot the STA of pairs of MUs with XCC above threshold.
    gui : bool, default True
        If True (default) a GUI for the visual inspection and manual selection
        of the tracking results will be called.
    gui_addrefsig : bool, default True
        If True, the REF_SIGNAL is plotted in front of the IDR with a
        separated y-axes. This is used only when gui=True.
    gui_refsig_channel : int or str, Default 0
        The name of the reference signal channel (dataframe column) to plot.
    gui_csv_separator : str, default "\t"
        The field delimiter used by the GUI to create the .csv copied to the
        clipboard. This is used only when gui=True.
    which : str {"munumber", "accuracy"}, default "munumber"
        How to remove the duplicated MUs.

        ``munumber``
            Duplicated MUs are removed from the file with more MUs.

        ``accuracy``
            The MU with the lowest accuracy is removed.
    custom_tracking_res : None or pd.DataFrame, default None
        If custom tracking results are provided, the internal tracking
        procedure is skipped and duplicates removal is performed based on the
        provided info.
    gui_parent : QWidget or None, default None
        Optional Qt parent used when embedding the tracking GUI.

    Returns
    -------
    emgfile1, emgfile2 : dict
        The original emgfiles without the duplicated MUs.
    tracking_res : pd.DataFrame
        The results of the tracking including the MU from file 1,
        MU from file 2 and the normalised cross-correlation value (XCC).
        If gui=True, an additional column indicating the inclusion/exclusion
        of the MUs pairs will also be present in tracking_res.
        If custom_tracking_res were provided, these will be returned instead.

    See also
    --------
    - remove_duplicates_within : Remove duplicate MUs within the same file
        based on discharge times.
    - sta : computes the STA of every MUs.
    - norm_twod_xcorr : normalised 2-dimensional cross-correlation of STAs of
        two MUs.
    - tracking : track MUs across two different files.
    - asksavemodule : Save the resulting emgfiles as openhdemg modules.

    Examples
    --------
    Remove duplicated MUs between two OPENHDEMG files and inspect the tracking
    outcome via a convenient GUI. Then save the emgfiles without duplicates
    as openhdemg modules.
    Of the 2 duplicated MUs, the one with the lowest accuracy is removed.

    >>> import openhdemg.library as emg
    >>> emgfile1 = emg.askopenfile(filesource="OPENHDEMG")
    >>> emgfile2 = emg.askopenfile(filesource="OPENHDEMG")
    >>> emgfile1, emgfile2, tracking_res = emg.remove_duplicates_between(
    ...     emgfile1,
    ...     emgfile2,
    ...     firings="all",
    ...     derivation="mono",
    ...     timewindow=50,
    ...     threshold=0.9,
    ...     matrixcode="GR08MM1305",
    ...     orientation=180,
    ...     gui=True,
    ...     which="accuracy",
    ... )
    >>> emg.asksavemodule(emgfile1)
    >>> emg.asksavemodule(emgfile2)

    Remove duplicated MUs between two OTB files and directly save the emgfiles
    without duplicates as openhdemg modules. The duplicates are removed from
    the file with more MUs.

    >>> import openhdemg.library as emg
    >>> emgfile1 = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> emgfile2 = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> emgfile1, emgfile2, tracking_res = emg.remove_duplicates_between(
    ...     emgfile1,
    ...     emgfile2,
    ...     firings="all",
    ...     derivation="mono",
    ...     timewindow=50,
    ...     threshold=0.9,
    ...     matrixcode="GR08MM1305",
    ...     orientation=180,
    ...     n_rows=None,
    ...     n_cols=None,
    ...     filter=True,
    ...     show=False,
    ...     gui=False,
    ...     which="munumber",
    ... )
    >>> emg.asksavemodule(emgfile1)
    >>> emg.asksavemodule(emgfile2)

    Remove duplicated MUs between two files where channels are sorted with a
    custom order and directly save the emgfiles without duplicates as
    openhdemg modules. Of the 2 duplicated MUs, the one with the lowest
    accuracy is removed.

    >>> import openhdemg.library as emg
    >>> import numpy as np
    >>> emgfile1 = emg.askopenfile(filesource="CUSTOMCSV")
    >>> emgfile2 = emg.askopenfile(filesource="CUSTOMCSV")
    >>> custom_sorting_order = [
    ...     [63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52,     51,],
    ...     [38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49,     50,],
    ...     [37, 36, 35, 34, 33, 32, 31, 30, 29, 28, 27, 26,     25,],
    ...     [12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23,     24,],
    ...     [11, 10,  9,  8,  7,  6,  5,  4,  3,  2,  1,  0, np.nan,],
    ... ]  # 13 rows and 5 columns
    >>> emgfile1, emgfile2, tracking_res = emg.remove_duplicates_between(
    ...     emgfile1,
    ...     emgfile2,
    ...     firings="all",
    ...     derivation="sd",
    ...     timewindow=50,
    ...     threshold=0.9,
    ...     matrixcode="Custom order",
    ...     orientation=180,
    ...     n_rows=None,
    ...     n_cols=None,
    ...     custom_sorting_order=custom_sorting_order,
    ...     filter=True,
    ...     show=False,
    ...     gui=False,
    ...     which="accuracy",
    ... )
    >>> emg.asksavemodule(emgfile1)
    >>> emg.asksavemodule(emgfile2)
    """

    # Work on deepcopies
    emgfile1 = copy.deepcopy(emgfile1)
    emgfile2 = copy.deepcopy(emgfile2)

    # Get tracking results to identify duplicated MUs
    if custom_tracking_res is None:
        tracking_res = tracking(
            emgfile1=emgfile1,
            emgfile2=emgfile2,
            firings=firings,
            derivation=derivation,
            timewindow=timewindow,
            threshold=threshold,
            matrixcode=matrixcode,
            orientation=orientation,
            n_rows=n_rows,
            n_cols=n_cols,
            custom_sorting_order=custom_sorting_order,
            custom_muaps=custom_muaps,
            exclude_belowthreshold=True,
            filter=filter,
            multiprocessing=multiprocessing,
            show=show,
            gui=gui,
            gui_addrefsig=gui_addrefsig,
            gui_refsig_channel=gui_refsig_channel,
            gui_csv_separator=gui_csv_separator,
            gui_parent=gui_parent,
        )
    else:
        tracking_res = custom_tracking_res

    # If the tracking gui has been used to include/exclude pairs, use the
    # included pairs only.
    if gui:
        tracking_res_cleaned = tracking_res[
            tracking_res["Inclusion"] == "Included"
        ]
    else:
        tracking_res_cleaned = tracking_res

    # Identify how to remove MUs
    if which == "munumber":
        if emgfile1["NUMBER_OF_MUS"] >= emgfile2["NUMBER_OF_MUS"]:
            # Remove MUs from emgfile1
            mus_to_remove = list(tracking_res_cleaned["MU_file1"])
            emgfile1 = delete_mus(
                emgfile=emgfile1, munumber=mus_to_remove, if_single_mu="remove"
            )

            return emgfile1, emgfile2, tracking_res

        else:
            # Remove MUs from emgfile2
            mus_to_remove = list(tracking_res_cleaned["MU_file2"])

            emgfile2 = delete_mus(
                emgfile=emgfile2, munumber=mus_to_remove, if_single_mu="remove"
            )

            return emgfile1, emgfile2, tracking_res

    elif which == "accuracy":
        # Create a list containing which MU to remove in which file based
        # on ACCURACY value.
        to_remove1 = []
        to_remove2 = []
        for i, row in tracking_res_cleaned.iterrows():
            acc1 = emgfile1["ACCURACY"].loc[int(row["MU_file1"])]
            acc2 = emgfile2["ACCURACY"].loc[int(row["MU_file2"])]

            if acc1[0] <= acc2[0]:
                # This MU should be removed from emgfile1
                to_remove1.append(int(row["MU_file1"]))
            else:
                # This MU should be removed from emgfile2
                to_remove2.append(int(row["MU_file2"]))

        # Delete the MUs
        emgfile1 = delete_mus(
            emgfile=emgfile1, munumber=to_remove1, if_single_mu="remove"
        )
        emgfile2 = delete_mus(
            emgfile=emgfile2, munumber=to_remove2, if_single_mu="remove"
        )

        return emgfile1, emgfile2, tracking_res

    else:
        raise ValueError(
            f"which can be one of 'munumber' or 'accuracy'. {which} was passed instead"
        )


def xcc_sta(sta):
    """
    Cross-correlation between the STA of adjacent channels.

    Calculate the normalised cross-correlation coefficient (XCC) between the
    MUs action potential shapes on adjacent channels.
    The XCC will be calculated for all the MUs and all the pairs of electrodes.

    Parameters
    ----------
    sta : dict
        The dict containing the spike-triggered average (STA) of all the MUs
        computed with the function sta().

    Returns
    -------
    xcc_sta : dict
        A dict containing the XCC for all the pairs of channels and all the
        MUs. This dict is organised as the sta dict.

    Examples
    --------
    Calculate the XCC of adjacent channels of the double differential
    derivation as done to calculate MUs conduction velocity.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ...     dividebycolumn=True
    ... )
    >>> dd = emg.double_diff(sorted_rawemg)
    >>> sta = emg.sta(
    ...     emgfile=emgfile,
    ...     sorted_rawemg=dd,
    ...     firings=[0, 50],
    ...     timewindow=50,
    ... )
    >>> xcc_sta = emg.xcc_sta(sta)
    """

    # Obtain the structure of the sta_xcc dict
    xcc_sta = copy.deepcopy(sta)

    # Access all the MUs and matrix columns
    for mu_number in sta:
        for matrix_col in sta[mu_number].keys():
            df = sta[mu_number][matrix_col]

            # Reverse matrix columns to start pairs comparison from the last
            reversed_col = list(df.columns)
            reversed_col.reverse()

            for pos, col in enumerate(reversed_col):
                if pos != len(reversed_col)-1:
                    # Use np.ndarrays for performance
                    this_c = df.loc[:, reversed_col[pos]].to_numpy()
                    next_c = df.loc[:, reversed_col[pos+1]].to_numpy()
                    xcc = norm_xcorr(sig1=this_c, sig2=next_c, out="max")
                else:
                    xcc = np.nan

                xcc_sta[mu_number][matrix_col][col] = xcc

            xcc_sta[mu_number][matrix_col] = xcc_sta[mu_number][matrix_col].drop_duplicates()

    return xcc_sta


def estimate_cv_via_mle(emgfile, signal):
    """
    Estimate signal conduction velocity via maximum likelihood estimation.

    This function can be used for the estimation of conduction velocity for 2
    or more signals. These can be either MUAPs or global EMG signals.

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile from whic "signal" has been
        extracted. This is used to know IED and FSAMP.
    signal : pd.DataFrame
        A dataframe containing the signals on which to estimate CV. The signals
        should be organised in colums.

    Returns
    -------
    cv : float
        The conduction velocity value in M/s.

    See also
    --------
    - MUcv_gui : Graphical user interface for the estimation of MUs conduction
        velocity.

    Examples
    --------
    Calculate the CV for the first MU (number 0) on the channels 31, 32, 34,
    34 that are contained in the second column ("col2") of the double
    differential representation of the MUAPs. First, obtain the spike-
    triggered average of the double differential derivation.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> emgfile = emg.filter_rawemg(emgfile)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ...     dividebycolumn=True
    ... )
    >>> dd = emg.double_diff(sorted_rawemg=sorted_rawemg)
    >>> sta = emg.sta(
    ...     emgfile=emgfile,
    ...     sorted_rawemg=dd,
    ...     firings=[0, 50],
    ...     timewindow=50,
    ... )

    Second, extract the channels of interest and estimate CV.

    >>> signal = sta[0]["col2"].loc[:, 31:34]
    >>> cv = estimate_cv_via_mle(emgfile=emgfile, signal=signal)
    """

    ied = emgfile["IED"]
    fsamp = emgfile["FSAMP"]

    # Work with numpy vectorised operations for better performance
    sig = signal.to_numpy()
    sig = sig.T

    # Select the signals used to determine the propagation direction.
    if np.shape(sig)[0] > 3:
        first = 1
        second = 2
    else:
        first = 0
        second = 1

    corr = np.correlate(sig[first, :], sig[second, :], mode="full")
    if np.argmax(corr) > len(corr) // 2:
        sig = np.flipud(sig)

    # Prepare the input 1D signals for find_mle_teta
    sig1 = sig[first, :]
    sig2 = sig[second, :]

    teta = find_mle_teta(
        sig1=sig1,
        sig2=sig2,
        ied=ied,
        fsamp=fsamp,
    )

    cv, teta = mle_cv_est(
        sig=sig,
        initial_teta=teta,
        ied=ied,
        fsamp=fsamp,
    )

    cv = abs(cv)

    return cv


def estimate_cv_via_mle_windowed(
    emgfile,
    signal,
    window_duration_seconds=1,
    overlap_seconds=0.5,
):
    """
    Estimate conduction velocity via MLE over consecutive time windows.

    This function extends estimate_cv_via_mle to consecutive or overlapping
    time windows. It can be used for the estimation of conduction velocity
    for 2 or more signals. These can be either MUAPs or global EMG signals,
    for example the double differential, single differential or sorted
    (monopolar, if already recorded in differential mode) representation of
    consecutive channels of the same electrode column.

    Channel inspection and selection are left to the user: the channels
    must be consecutive electrodes aligned along the direction of the
    muscle fibres, selected so that action potentials propagate
    consistently across them (avoiding the innervation zone and tendon
    regions). This function does not calculate the cross-correlation
    coefficient (XCC) and does not provide a graphical interface.

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile from which "signal" has been
        extracted. This is used to know IED and FSAMP.
    signal : pd.DataFrame
        A dataframe containing the signals on which to estimate CV. The
        signals should be organised in columns, ordered along the direction
        of propagation of the action potentials. At least two channels are
        required and the signals must not contain NaN or infinite values.
    window_duration_seconds : float, default 1
        Duration of each estimation window in seconds. Only complete
        windows are analysed; a trailing partial window is discarded.
        It must correspond to more samples than the maximum delay searched
        by the estimator, ``ceil(IED / 1000 * FSAMP)`` samples (the delay
        at the minimum CV of 1 m/s); shorter windows raise ``ValueError``.
    overlap_seconds : float, default 0.5
        Overlap between consecutive windows in seconds. Considering a
        window_duration_seconds of 1 second, an overlap of 0.5 seconds
        means a 50% overlap. It must be smaller than
        window_duration_seconds.

    Returns
    -------
    cv : pd.DataFrame
        A dataframe with one row per window and the following columns:

        - ``Start_Sample``: first sample of the window (inclusive).
        - ``End_Sample``: last sample of the window (exclusive, following
          Python indexing).
        - ``Start_Seconds``: start of the window in seconds.
        - ``End_Seconds``: end of the window in seconds.
        - ``CV``: estimated conduction velocity (m/s).

    See also
    --------
    - estimate_cv_via_mle : Estimate signal conduction velocity via
      maximum likelihood estimation.
    - diff : Calculate single differential of RAW_SIGNAL on matrix rows.
    - double_diff : Calculate double differential of RAW_SIGNAL on matrix
      rows.
    - run_mle_mucv_gui : Graphical user interface for the estimation of MU
      conduction velocity via Maximum Likelihood Estimation.

    Examples
    --------
    Estimate CV over 1-second windows with 0.5 seconds of overlap, using
    channels 2 to 5 of the second column ("col2") of the double
    differential derivation.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.askopenfile(filesource="OTB", otb_ext_factor=8)
    >>> emgfile = emg.filter_rawemg(emgfile)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile=emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ...     dividebycolumn=True,
    ... )
    >>> dd = emg.double_diff(sorted_rawemg=sorted_rawemg)
    >>> signal = dd["col2"].iloc[:, 2:6]
    >>> cv = emg.estimate_cv_via_mle_windowed(
    ...     emgfile=emgfile,
    ...     signal=signal,
    ...     window_duration_seconds=1,
    ...     overlap_seconds=0.5,
    ... )
    >>> print(cv)
       Start_Sample  End_Sample  Start_Seconds  End_Seconds    CV
    0             0        2048            0.0          1.0  4.12
    1          1024        3072            0.5          1.5  4.08
    """

    if not isinstance(signal, pd.DataFrame):
        raise TypeError(
            "signal must be a pd.DataFrame with the channels organised in "
            f"columns. {type(signal)} was passed instead."
        )
    if signal.shape[1] < 2:
        raise ValueError(
            "signal must contain at least two channels to estimate CV. "
            f"{signal.shape[1]} channel(s) were passed instead."
        )
    if signal.shape[0] < 2:
        raise ValueError("signal must contain at least two samples.")
    if not np.isfinite(signal.to_numpy(dtype=float)).all():
        raise ValueError(
            "signal must not contain NaN or infinite values. Exclude the "
            "channels that are not available (e.g. missing electrodes) "
            "before estimating CV."
        )
    if window_duration_seconds <= 0:
        raise ValueError("window_duration_seconds must be a positive number.")
    if overlap_seconds < 0:
        raise ValueError("overlap_seconds must be >= 0.")
    if overlap_seconds >= window_duration_seconds:
        raise ValueError(
            "overlap_seconds must be smaller than the "
            "window_duration_seconds."
        )

    fsamp = emgfile["FSAMP"]
    n_samples = signal.shape[0]
    window_samples = int(round(fsamp * window_duration_seconds))
    overlap_samples = int(round(fsamp * overlap_seconds))

    # find_mle_teta() searches delays up to the one corresponding to the
    # minimum CV of 1 m/s, i.e. ceil(IED / 1000 * FSAMP) samples. A window
    # must be longer than that maximum delay, otherwise the estimator's
    # slices have mismatched lengths and fail with a broadcasting error.
    max_delay_samples = int(np.ceil(emgfile["IED"] / 1000 * fsamp))
    if window_samples <= max_delay_samples:
        raise ValueError(
            "window_duration_seconds is too short: it corresponds to "
            f"{window_samples} sample(s) at FSAMP={fsamp} Hz, but the "
            "estimator searches delays up to "
            f"{max_delay_samples} sample(s) for IED={emgfile['IED']} mm. "
            "Increase window_duration_seconds to more than "
            f"{max_delay_samples / fsamp} seconds."
        )
    if window_samples > n_samples:
        raise ValueError(
            "window_duration_seconds is longer than the signal: "
            f"{window_samples} samples requested for a signal of "
            f"{n_samples} samples. Reduce window_duration_seconds."
        )
    if overlap_samples >= window_samples:
        raise ValueError(
            "overlap_seconds must be smaller than the "
            "window_duration_seconds."
        )

    step_samples = window_samples - overlap_samples

    rows = []
    # Only complete windows are analysed: range stops at the last start
    # whose window fits entirely in the signal, so a trailing partial
    # window is discarded.
    for start in range(0, n_samples - window_samples + 1, step_samples):
        end = start + window_samples
        window = signal.iloc[start:end]

        cv = estimate_cv_via_mle(emgfile=emgfile, signal=window)

        rows.append({
            "Start_Sample": start,
            "End_Sample": end,
            "Start_Seconds": start / fsamp,
            "End_Seconds": end / fsamp,
            "CV": cv,
        })

    return pd.DataFrame(rows)


class MUcv_gui():
    """
    The class MUcv_gui has been deprecated. Please use the function
    run_mle_mucv_gui instead. This offers additional parameters.
    """
    def __init__(
        self,
        emgfile,
        sorted_rawemg,
        n_firings=[0, 50],
        muaps_timewindow=50,
        figsize=[25, 20],
        csv_separator="\t",
    ):
        warnings.warn(
            self.__doc__.replace("\n", " "), DeprecationWarning, stacklevel=2,
        )
        self.res_df = run_mle_mucv_gui(
            emgfile,
            sorted_rawemg=sorted_rawemg,
            n_firings=n_firings,
            muaps_timewindow=muaps_timewindow,
            csv_separator=csv_separator,
            return_results=True,
        )


def run_mle_mucv_gui(
    emgfile,
    sorted_rawemg,
    n_firings=[0, 50],
    muaps_timewindow=50,
    diff_mode="double",
    csv_separator="\t",
    parent=None,
    return_results=False,
):
    """
    Run the Graphical User Interface for the estimation of MU conduction
    velocity via Maximum Likelihood Estimation.

    It allows to estimate also the amplitude of the action potentials
    (root mean square - RMS).

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile.
    sorted_rawemg : dict
        A dict containing the sorted electrodes.
        Every key of the dictionary represents a different column of the
        matrix.
        Rows are stored in the dict as a pd.DataFrame.
    n_firings : list or str {"all"}, default [0, 50]
        The range of firings to be used for the STA.
        If a MU has less firings than the range, the upper limit
        is adjusted accordingly.

        ``all``
            The STA is calculated over all the firings.
    muaps_timewindow : int, default 50
        Timewindow to compute ST MUAPs in milliseconds.
    diff_mode : str {"double", "single", "mono"}, default double
        The type of differential derivation to use.

        ``double``
            Double differential derivation.

        ``single``
            Single differential derivation.

        ``mono``
            No differential derivation applied. This should only be used if the
            EMG signal is already recorded or converted to a differential
            mode. MU CV should never be estimated on the monopolar signal.
    csv_separator : str, default "\t"
        The field delimiter used to create the .csv copied to the clipboard.
    parent : QWidget or None, default None
        Optional Qt parent used when embedding the CV window.
    return_results : bool, default False
        If True, return the result DataFrame directly. If False, return the
        closed window for backward compatibility.

    Returns
    -------
    QtWidget or pandas.DataFrame
        The closed window when ``return_results=False``. Otherwise, the
        transferred result DataFrame.

    See also
    --------
    - MLE_MUCV_gui : Graphical User Interface for the estimation of MU
    conduction velocity via Maximum Likelihood Estimation.
    - estimate_cv_via_mle : Estimate signal conduction velocity via maximum
        likelihood estimation.

    Examples
    --------
    Run the GUI for MU CV estimation via MLE.

    >>> import openhdemg.library as emg
    >>> emgfile = emg.emg_from_samplefile()
    >>> emgfile = emg.filter_rawemg(emgfile)
    >>> sorted_rawemg = emg.sort_rawemg(
    ...     emgfile,
    ...     code="GR08MM1305",
    ...     orientation=180,
    ...     dividebycolumn=True
    ... )
    >>> gui = emg.run_mle_mucv_gui(
    ...     emgfile=emgfile,
    ...     sorted_rawemg=sorted_rawemg,
    ...     n_firings=[0, 50],
    ...     muaps_timewindow=50,
    ...     diff_mode="double",
    ... )

    Get the results for further processing

    >>> results = gui.take_results()
             CV        RMS       XCC Column  From_Row  To_Row
    0  3.825479  84.266813  0.958324   col1         8      10
    1  0.000000   0.000000  0.000000    0.0         0       0
    2  3.802607  25.026962  0.958163   col2         3       7
    3  3.596453  30.766466  0.918730   col2         5       7
    4  0.000000   0.000000  0.000000    0.0         0       0

    ![](md_graphics/docstrings/muap/mle_mucv_gui.png)
    """

    _app, _, path_to_icon = check_app()

    # Execute in blocking mode
    window = MLE_MUCV_gui(
        emgfile,
        sorted_rawemg,
        n_firings=n_firings,
        muaps_timewindow=muaps_timewindow,
        diff_mode=diff_mode,
        csv_separator=csv_separator,
        path_to_icon=path_to_icon,
        parent=parent,
    )
    run_window_blocking(
        window,
        window.mle_mucv_gui_window_closed,
    )

    if return_results:
        return window.take_results()
    return window


class MLE_MUCV_gui(QMainWindow):
    """
    Graphical User Interface for the estimation of MU conduction velocity via
    Maximum Likelihood Estimation.

    It allows to estimate also the amplitude of the action potentials
    (root mean square - RMS).

    Check the implementation of ``run_mle_mucv_gui()`` to see how it can be
    used. It is always suggested to call the ``MLE_MUCV_gui`` from
    ``run_mle_mucv_gui()`` instead of directly running its instance, as
    this is also managing the ``QApplication``.

    Parameters
    ----------
    emgfile : dict
        The dictionary containing the emgfile.
    sorted_rawemg : dict
        A dict containing the sorted electrodes.
        Every key of the dictionary represents a different column of the
        matrix.
        Rows are stored in the dict as a pd.DataFrame.
    n_firings : list or str {"all"}, default [0, 50]
        The range of firings to be used for the STA.
        If a MU has less firings than the range, the upper limit
        is adjusted accordingly.

        ``all``
            The STA is calculated over all the firings.
    muaps_timewindow : int, default 50
        Timewindow to compute ST MUAPs in milliseconds.
    diff_mode : str {"double", "single", "mono"}, default double
        The type of differential derivation to use.

        ``double``
            Double differential derivation.

        ``single``
            Single differential derivation.

        ``mono``
            No differential derivation applied. This should only be used if the
            EMG signal is already recorded or converted to a differential
            mode. MU CV should never be estimated on the monopolar signal.
    csv_separator : str, default "\t"
        The field delimiter used to create the .csv copied to the clipboard.
    path_to_icon : None or str, default None
        The path to the window icon. Use none if this widget inherits from a
        parent.
    parent : QWidget or None, default None
        Optional parent used when embedding the CV window.

    Attributes
    ----------
    res_df : pd.DataFrame
        The dataframe containing the estimated CV, RMS, XCC and the selected
        channels. Call :meth:`take_results` after the window closes to transfer
        ownership to the caller.

    Signals
    -------
    - mle_mucv_gui_window_closed : Qt Signal. Emitted when the MLE_MUCV_gui
        window is closed by the user. Can be used to block code execution
        until the window is closed.

    See also
    --------
    - run_mle_mucv_gui : Run the GUI for estimating MU conduction velocity via
        Maximum Likelihood Estimation.
    - estimate_cv_via_mle : Estimate signal conduction velocity via maximum
        likelihood estimation.
    """

    # Signals
    mle_mucv_gui_window_closed = Signal()  # Emitted when window is closed

    def __init__(
        self,
        emgfile,
        sorted_rawemg,
        n_firings=[0, 50],
        muaps_timewindow=50,
        diff_mode="double",
        csv_separator="\t",
        path_to_icon=None,
        parent=None,
    ):
        self._cleaned_up = False

        # On start, compute the necessary information
        self.emgfile = emgfile
        if diff_mode == "double":
            differential = double_diff(sorted_rawemg)
        elif diff_mode == "single":
            differential = diff(sorted_rawemg)
        elif diff_mode == "mono":
            differential = sorted_rawemg
        else:
            raise ValueError(
                "diff_mode can only be 'double', 'single' or 'mono'. " +
                f"'{diff_mode}' was passed instead."
            )

        self.st = sta(
            emgfile=emgfile,
            sorted_rawemg=differential,
            firings=n_firings,
            timewindow=muaps_timewindow,
        )
        self.sta_xcc = xcc_sta(self.st)
        self.csv_separator = csv_separator

        # Prepare a table to store the results
        self.res_df = pd.DataFrame(
            data=0.00,
            index=[*range(self.emgfile["NUMBER_OF_MUS"])],
            columns=["CV", "RMS", "XCC", "Column", "From_Row", "To_Row"],
        )
        # Set the dtypes for each column
        self.res_df = self.res_df.astype({
            "CV": "float64",
            "RMS": "float64",
            "XCC": "float64",
            "Column": "string",
            "From_Row": "int64",
            "To_Row": "int64",
        })

        # Set up the GUI
        super().__init__(parent)
        self.setWindowTitle("MU CV estimation via MLE")
        if path_to_icon is not None:
            icon = QIcon(path_to_icon)
            self.setWindowIcon(icon)

        # Place a status bar to enable grip
        self.status_bar = self.statusBar()
        self.status_bar.setSizeGripEnabled(True)

        # Figure placeholder
        self.figure = None

        # --- Create central widget ---
        # Top control bar with labels and widgets
        control_layout = QVBoxLayout()
        label_row = QHBoxLayout()
        widget_row = QHBoxLayout()
        rows_width = 150

        # Labels
        labels = ["MU number", "Column", "From row", "To row", ""]
        for text in labels:
            label = QLabel(text)
            label.setAlignment(Qt.AlignLeft)
            label_row.addWidget(label)
            label.setFixedWidth(rows_width)
            if text == "MU number":
                label_row.addStretch()

        # Dropdowns and button
        self.combo_munumber = QComboBox()
        self.combo_munumber.setFixedWidth(rows_width)
        self.combo_col = QComboBox()
        self.combo_col.setFixedWidth(rows_width)
        self.combo_fromrow = QComboBox()
        self.combo_fromrow.setFixedWidth(rows_width)
        self.combo_torow = QComboBox()
        self.combo_torow.setFixedWidth(rows_width)
        self.estimate_button = QPushButton("Estimate")
        self.estimate_button.setFixedWidth(rows_width)

        # Populate dropdowns with items
        mu_names = [str(n) for n in range(self.emgfile["NUMBER_OF_MUS"])]
        column_names = list(self.st[0].keys())
        row_names = [
            str(r) for r in range(len(self.st[0][column_names[0]].columns))
        ]

        self.combo_munumber.addItems(mu_names)
        self.combo_col.addItems(column_names)
        self.combo_fromrow.addItems(row_names)
        self.combo_torow.addItems(row_names)
        self.combo_torow.setCurrentIndex(self.combo_torow.count() - 1)

        # Add to widget row
        widget_row.addWidget(self.combo_munumber)
        widget_row.addStretch()
        widget_row.addWidget(self.combo_col)
        widget_row.addWidget(self.combo_fromrow)
        widget_row.addWidget(self.combo_torow)
        widget_row.addWidget(self.estimate_button)

        # Connect left widgets
        self.combo_munumber.currentTextChanged.connect(self.gui_plot)
        self.estimate_button.clicked.connect(self.compute_cv)

        # Combine into a top widget to prevent vertical expansion
        top_widget = QWidget()
        control_layout.addLayout(label_row)
        control_layout.addLayout(widget_row)
        top_widget.setLayout(control_layout)
        top_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        # Create figure canvas
        self.fig_canvas = FigureCanvasQTAgg()

        # Add to main layout
        container = QWidget()
        self.cw_layout = QVBoxLayout()
        self.cw_layout.setContentsMargins(0, 0, 0, 0)
        self.cw_layout.addWidget(top_widget)
        self.cw_layout.addWidget(self.fig_canvas)
        container.setLayout(self.cw_layout)
        self.setCentralWidget(container)

        # --- Create right dock widget ---
        right_widget = QWidget()
        layout = QVBoxLayout(right_widget)
        layout.setContentsMargins(5, 5, 5, 0)
        layout.setSpacing(5)

        # Button on top
        self.copy_button = QPushButton("Copy results")
        self.copy_button.clicked.connect(self.copy_to_clipboard)
        layout.addWidget(self.copy_button)

        # Expanding text box with scrollbars
        self.text_box = QPlainTextEdit()
        self.text_box.setReadOnly(True)
        self.text_box.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("Courier New")
        font.setStyleHint(QFont.Monospace)
        self.text_box.setFont(font)
        self.text_box.setPlainText(self.res_df.to_string(float_format="%.2f"))
        layout.addWidget(self.text_box, stretch=1)

        # Put this widget directly in a dock
        dock = QDockWidget("Output")
        dock.setWidget(right_widget)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        dock.setFeatures(
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
        )
        dock.setMinimumWidth(325)

        # Display the MUAPs from the first MU at startup
        self.gui_plot(self.combo_munumber.currentText())

    def clear_figure_and_canvas(self, delete_canvas=False):
        """Release the current Figure and optionally destroy its canvas."""

        release_canvas_figure(getattr(self, "fig_canvas", None))
        self.figure = None

        if delete_canvas:
            close_and_delete_widget(
                self.fig_canvas,
                self.cw_layout,
                release_figure=True,
            )
            self.fig_canvas = None

        # Force garbage collection to fasten memory cleanup
        gc.collect()

    # Define functions necessary for the GUI
    # Use empty docstrings to hide the functions from the documentation.
    def gui_plot(self, text):
        # The text is automatically passed from the connected signal.
        # Plot the MUAPs used to estimate CV.

        # Free memory
        self.clear_figure_and_canvas()

        # Get MU number
        mu = int(text)

        # Get the figure
        self.figure = plot_muaps_for_cv(
            sta_dict=self.st[mu],
            xcc_sta_dict=self.sta_xcc[mu],
            tight_layout=False,
            showimmediately=False,
            use_plt=False,
        )
        self.figure.subplots_adjust(
            left=0.05, right=0.95, top=0.9, bottom=0.05,
        )

        set_canvas_figure(self.fig_canvas, self.figure)

    def copy_to_clipboard(self):
        # Copy the dataframe to clipboard in csv format.

        self.res_df.to_clipboard(excel=True, sep=self.csv_separator)

    # Define functions for cv estimation
    def compute_cv(self):
        # Compute conduction velocity.

        # Get the muaps of the selected columns.
        current_mu = int(self.combo_munumber.currentText())
        current_col = self.combo_col.currentText()
        sig = self.st[current_mu][current_col]
        from_row = int(self.combo_fromrow.currentText())
        to_row = int(self.combo_torow.currentText())
        if to_row <= from_row:
            QMessageBox.critical(
                self,
                "Invalid Range",
                "'To row' must be greater than 'From row'",
            )
            return

        col_list = list(range(from_row, to_row + 1))
        sig = sig.iloc[:, col_list]

        # Verify that the signal is correctly oriented
        if len(sig) < len(sig.columns):
            raise ValueError(
                "The number of signals exceeds the number of samples. " +
                "Verify that each row represents a signal"
            )

        # Estimate CV
        cv = estimate_cv_via_mle(emgfile=self.emgfile, signal=sig)

        # Calculate RMS
        sig = sig.to_numpy()
        rms = np.mean(np.sqrt((np.mean(sig**2, axis=0))))

        # Update the self.res_df and the self.text_box
        self.res_df.loc[current_mu, "CV"] = cv
        self.res_df.loc[current_mu, "RMS"] = rms

        xcc_col_list = list(range(from_row + 1, to_row + 1))
        xcc = self.sta_xcc[current_mu][current_col].iloc[:, xcc_col_list]
        xcc = xcc.mean().mean()
        self.res_df.loc[current_mu, "XCC"] = xcc

        self.res_df.loc[current_mu, "Column"] = current_col
        self.res_df.loc[current_mu, "From_Row"] = from_row
        self.res_df.loc[current_mu, "To_Row"] = to_row

        self.text_box.setPlainText(self.res_df.to_string(float_format="%.2f"))

    def take_results(self):
        """Transfer the CV result DataFrame out of the closed window."""

        if self.res_df is None:
            raise RuntimeError(
                "The CV results are unavailable or were already retrieved."
            )

        results = self.res_df
        self.res_df = None
        self.cleanup(preserve_results=False)

        try:
            self.setParent(None)
            self.deleteLater()
        except RuntimeError:
            pass

        return results

    def cleanup(self, preserve_results=True):
        """Release plotting objects and input data retained by the CV window."""

        if self._cleaned_up:
            if not preserve_results:
                self.res_df = None
            return
        self._cleaned_up = True

        combo = getattr(self, "combo_munumber", None)
        if combo is not None:
            try:
                combo.currentTextChanged.disconnect(self.gui_plot)
            except (RuntimeError, TypeError):
                pass

        estimate_button = getattr(self, "estimate_button", None)
        if estimate_button is not None:
            try:
                estimate_button.clicked.disconnect(self.compute_cv)
            except (RuntimeError, TypeError):
                pass

        copy_button = getattr(self, "copy_button", None)
        if copy_button is not None:
            try:
                copy_button.clicked.disconnect(self.copy_to_clipboard)
            except (RuntimeError, TypeError):
                pass

        self.clear_figure_and_canvas(delete_canvas=True)

        text_box = getattr(self, "text_box", None)
        if text_box is not None:
            try:
                text_box.clear()
            except RuntimeError:
                pass

        self.emgfile = None
        self.st = None
        self.sta_xcc = None
        self.combo_munumber = None
        self.combo_col = None
        self.combo_fromrow = None
        self.combo_torow = None
        self.estimate_button = None
        self.copy_button = None
        self.text_box = None
        self.status_bar = None

        if not preserve_results:
            self.res_df = None

        gc.collect()

    def closeEvent(self, event):
        # Ask user whether to exit and clear memory
        reply = QMessageBox.question(
            self,
            "Exit MU CV estimation?",
            "The estimated results will be returned to the caller.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply == QMessageBox.No:
            event.ignore()
            return

        self.cleanup(preserve_results=True)

        # Emit a closing signal
        self.mle_mucv_gui_window_closed.emit()

        # Always call the base method to ensure normal closing behavior
        super().closeEvent(event)
