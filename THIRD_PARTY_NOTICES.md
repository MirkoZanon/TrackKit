# Third-party software

TrackKit's own code is under the MIT licence (see `LICENSE`). Nothing from other projects is included in this
repository; the libraries below are downloaded from PyPI when TrackKit is set up.

| Package | Used for | Licence |
|---|---|---|
| [Flask](https://flask.palletsprojects.com/) (with Werkzeug, Jinja2, …) | the local web server | BSD-3-Clause |
| [NumPy](https://numpy.org/) | arrays | BSD-3-Clause |
| [SciPy](https://scipy.org/) | filters, interpolation | BSD-3-Clause |
| [opencv-python-headless](https://github.com/opencv/opencv-python) | reading video frames | Apache-2.0 (OpenCV); the wheels include FFmpeg under LGPL-2.1 |
| [h5py](https://www.h5py.org/) | reading / writing .h5 files | BSD-3-Clause |
| [Pillow](https://python-pillow.org/) | images | MIT-CMU (HPND) |
| [Requests](https://requests.readthedocs.io/) | update check | Apache-2.0 |
| [pynwb](https://github.com/NeurodataWithoutBorders/pynwb) (with hdmf, pandas, …) | writing NWB files | BSD-3-Clause |
| [ndx-pose](https://github.com/rly/ndx-pose) | the NWB pose extension | BSD-3-Clause |

## File formats

TrackKit reads and writes the file formats of [DeepLabCut](https://github.com/DeepLabCut/DeepLabCut),
[SLEAP](https://github.com/talmolab/sleap), [Ultralytics YOLO](https://github.com/ultralytics/ultralytics),
[Anipose](https://github.com/lambdaloop/anipose), [DANNCE](https://github.com/spoonsso/dannce),
[Facemap](https://github.com/MouseLand/facemap), [MMPose](https://github.com/open-mmlab/mmpose),
[idtracker.ai](https://gitlab.com/polavieja_lab/idtrackerai) and [TRex](https://github.com/mooch443/trex). It does not
contain or call code of these projects. Please cite the tool you used for tracking in your publications.
