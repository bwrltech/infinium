#ifndef slic3r_GUI_Edition_hpp_
#define slic3r_GUI_Edition_hpp_

#include <string>
#include <vector>

namespace Slic3r {
namespace GUI {

// A single-printer edition of the slicer, e.g. "Infinium 3idea": the same program, packed with only that
// printer's profiles and a resources/edition.json naming it (scripts/make_edition.py, editions/<name>/).
// Without edition.json this is the normal slicer with every printer and nothing here changes anything.
struct Edition
{
    bool                     active{false};
    std::string              key;          // settings folder name instead of SLIC3R_APP_KEY, so editions never mix
    std::string              name;         // shown in the window title, e.g. "Infinium 3idea"
    std::string              vendor;       // the printer installed and selected on the first start...
    std::string              model;
    std::vector<std::string> nozzles;      // nozzle variants installed, e.g. 0.4 0.6 0.8 1.0
    std::string              nozzle;       // ...and the one selected first
    std::vector<std::string> filaments;    // filaments installed; the first is selected
    std::string              printer_link; // helper started with the app (USB printers), next to the executable

    // "Infinium 3idea", or the normal application name.
    std::string full_name() const;
};

// Read once from resources/edition.json; resources_dir() must be set already (it is, before the GUI starts).
const Edition& edition();

} // namespace GUI
} // namespace Slic3r

#endif // slic3r_GUI_Edition_hpp_
