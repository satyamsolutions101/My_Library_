# 📚My_Library_

# An ashthetic offline way of storing your books PDF.

Your PDFs sit as book spines on wooden shelves in a cosy room, with a potted plant and a warm lamp. Click a book to open the PDF, drag books around, and let the app sort a whole folder of PDFs onto the right shelves for you.

# No account, no internet and no tracking. All stays on your PC.
<img width="927" height="937" alt="MyLibrary" src="https://github.com/user-attachments/assets/a85883e9-7ee8-4acd-abf9-a305a6974803" /> <img width="540" height="670" alt="MyLibrary" src="https://github.com/user-attachments/assets/f4aef5f2-62cb-4ca6-90a3-c4b710809082" />




• Contents                                                                                                                                                                                                                                                      
• How it works                                                                                                                                                                                                                                                  
• Prerequisites                                                                                                                                                                                                                                                 
• Getting started                                                                                                                                                                                                                                               
• Features                                                                                                                                                                                                                                                      
• How to use                                                                                                                                                                                                                                                    
• Smart sorting (Import folder and drag and drop)                                                                                                                                                                                                               
• Where your data is stored                                                                                                                                                                                                                                     
• Troubleshooting                                                                                                                                                                                                                                               
• Privacy                                                                                                                                                                                                                                                       
• How it works                                                                                                                                                                                                                                                  

MyLibrary.py is a single Python file. When you start it, it runs a small program on your own computer and opens the library in your web browser. The program does the work that a web page alone cannot do, such as opening your PDFs in your PDF app and opening the folder that holds a PDF.

                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            
# Prerequisites
                                                                                                                                                                                                                                                              
Python 3 (3.8 or newer is recommended) with tkinter. tkinter provides the "choose a file / folder" windows. No pip install is needed, because the program uses only Python's built-in modules.                                                                
Windows: install Python from python.org and tick "Add Python to PATH". tkinter is included.                                                                                                                                                                   
macOS: the installer from python.org includes tkinter. If you installed Python with Homebrew, also run brew install python-tk.                                                                                                                                
Linux: install tkinter with your package manager, for example sudo apt install python3-tk.                                                                                                                                                                    
A modern web browser (Chrome, Edge, Firefox and so on) to show the library. The program opens it for you.                                                                                                                                                     
A default PDF app (Edge, Chrome, Adobe Reader, Preview and so on), used when you click a book.                                                                                                                                                                
No internet connection is needed.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         
                                                                                                                                                                                                                                                              
# Getting started                                                                                                                                                                                                                                              
Download Library.py.                                                                                                                                                                                                                                          
Start it in one of these ways:                                                                                                                                                                                                                                
Windows: double-click MyLibrary.py, or open a terminal in its folder and run python Library.py.                                                                                                                                                                 
macOS / Linux: run python3 MyLibrary.py in a terminal.                                                                                                                                                                                                          
A small window or terminal stays open, and the library opens in your browser at an address like http://127.0.0.1:8765/.                                                                                                                                       
Keep that window open while you use the library. Close it to quit.                                                                                                                                                                                            
Click an empty book and choose a PDF to add your first book.                                                                                                                                                                                                  
                                                                                                                                                                                                                                                              
If something goes wrong while starting, the program prints the error and waits instead of closing, so you can read it.                                                                                                                                        
                                           
# Features

Shelves and books

Wooden bookcase with shelves of 14 book slots each.
Add as many shelves as you like with + Add shelf, and remove one with 🗑 Remove shelf (your original PDFs are never deleted).
Click an empty book to add a PDF. The book takes the PDF's file name, and the name's text size shrinks automatically so the whole name fits.
Click a book to open the PDF directly in your default PDF app.

Right-click menu on a book

Replace book (PDF): swap in a different PDF.
Rename book: give it any name you like.
Open file location: opens the folder that holds the PDF, with the file selected where possible.
Delete book: removes it from the library only.

Organising
______________________________________________________________________________________________________________________________________________________________________________________________________________________________________________________________

Shelf name tags: click the label above a shelf to name it, for example "Study Material". The tag becomes a gold plate.
Drag and drop books: hold the left mouse button on a book and drop it on any slot on any shelf. A free slot moves the book, and a taken slot swaps the two books.
Drop PDFs from your computer: drag PDF files from your file explorer straight onto the page.
Import folder: pick a folder and every PDF in it is sorted onto the best matching shelf automatically. The folder is remembered and re-checked every time you open or refresh the page until you choose a different one, and its name is shown on screen.
Search: a search bar at the bottom of the page. Matching books pop out of their shelf with a gold glow.

Look and feel

A small indoor plant on the top shelf and a warm table lamp on the second shelf. Click the lamp to switch it on or off.
Works fully offline.

Safety

The library remembers where each PDF lives on your computer, and also keeps a safety copy. If you move or delete the original, the book still opens from the copy.


# Smart sorting (Import folder and drag and drop)

When the app decides where a PDF goes, it compares the PDF's name with your shelf name tags:

A book name that contains the whole shelf name scores highest.
Shared words count, and so do similar word forms (for example "program" and "programming").
Common topics are recognised. A shelf called Study Material will receive "Physics Notes" and "Maths Formula Sheet". A shelf called Finance will receive "Electricity Bill" and "Salary Slip". A shelf called Work will receive "Resume".
If no shelf matches, the PDF goes to the bottom shelf. If the bottom shelf is full, a new shelf is added below it.

Tips:

Sorting only works well once your shelves have name tags. Without tags, everything goes to the bottom shelf.
Only PDFs directly inside the chosen folder are imported, not those in sub-folders.
A PDF that is already in the library is skipped, so importing again never creates duplicates.
A PDF you delete on purpose is not brought back by the automatic re-check. Choosing the folder again imports everything in it afresh.

When you drop PDFs from your computer:

On a book slot: the PDF goes into that slot. If the slot is taken, it goes to the next free slot on that shelf.
On a shelf: it goes to that shelf's first free slot.
Anywhere else on the page: it is sorted automatically as described above.
A browser never tells a web page where a dropped file lives on your computer, so the app keeps a copy of each dropped PDF inside its own library folder. Open file location for those books opens that folder, and deleting the book removes the copy.        

# Where your data is stored

A folder named .pdf_library inside your home folder:

Windows: C:\Users\<you>\.pdf_library
macOS / Linux: ~/.pdf_library

Inside it:

books.json holds your shelves, book names, tags and the remembered import folder.
files/ holds the safety copies of your PDFs.

To back up or move your library, copy the whole .pdf_library folder.

# Troubleshooting

Double-clicking MyLibrary.py does nothing, or a window flashes and closes Python is probably not installed, or it was installed without "Add Python to PATH". Reinstall it from python.org and tick that option, or open a terminal and run python MyLibrary.py to see the message.

Clicking an empty book shows "Could not open the file chooser" tkinter is missing. Reinstall Python from python.org (keep "tcl/tk and IDLE" ticked), or install python3-tk on Linux.

I do not see a new feature after updating The old program is probably still running. Close the old window and the old browser tab, delete the old file, then start the new one. The version number is shown at the end of the line under the title.

A book is greyed out The original PDF was moved or deleted and there is no safety copy. Right-click the book and choose Replace book.

The page says "Cannot reach the library program" The program window was closed. Start MyLibrary.py again.

Port already in use The program normally uses port 8765 and falls back to a free port automatically. The address is printed in the program window.

The import folder shows "folder not found" The folder was moved, renamed or deleted. Click 📁 Import folder and choose it again.

# Privacy

Nothing is uploaded and nothing is sent over the internet.
The program listens only on your own computer (127.0.0.1) and accepts requests only from its own page.
Your original PDFs are never modified or deleted by this app. Removing a book only removes it from the library.
Contributing and licence

Ideas and improvements are welcome. Open an issue or a pull request.

<img width="540" height="670" alt="MyLibrary" src="https://github.com/user-attachments/assets/db5c17aa-de95-49cb-b706-f528ae2f05cc" />
