import sys
from PyQt5.QtWidgets import QApplication, QWidget, QPushButton, QLineEdit, QVBoxLayout


app = QApplication(sys.argv)
window = QWidget()
layout = QVBoxLayout()



from resonance_foreign_driver import Driver
driver = Driver("PyGame")


def messageCallback(msg, timestamp):
    print(msg, timestamp)
driver.inputMessageStream("in_message", messageCallback)
driver.inputDataStream("in_data", messageCallback)



send_msg = driver.outputMessageStream("out_message")

textbox1 = QLineEdit("Some message")
button1 = QPushButton('Send message')

def on_button1_clicked():
    send_msg(textbox1.value())

button1.clicked.connect(on_button1_clicked)
layout.addWidget(textbox1)
layout.addWidget(button1)



window.setLayout(layout)
window.show()
app.exec()
